"""
Project Manager
Handles project creation, serialization, and dataset management with embedded pipeline metadata.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
import polars as pl
import zipfile
import io


class Dataset:
    """Represents a dataset with transformation pipeline metadata."""

    def __init__(self, id: str = None, name: str = "", dataframe: pl.DataFrame = None,
                 source_file_path: str = None, source_sheet_name: str = None,
                 source_dataset_ids: List[str] = None, source_operation: str = None,
                 source_params: Optional[Dict[str, Any]] = None, source_output: Optional[str] = None,
                 input_slot: Optional[str] = None, recipe_kind: Optional[str] = None):
        self.id = id or str(uuid.uuid4())
        self.name = name
        self.original_dataframe: pl.DataFrame = dataframe
        self.transformation_pipeline = None
        # Where this dataset was originally imported from, if it was a file
        # import (None for pasted/generated data) — lets "Refresh" re-read
        # the source and replay all steps against the fresh data.
        self.source_file_path = source_file_path
        self.source_sheet_name = source_sheet_name
        # Dataset-level lineage: which other dataset(s) this one was derived
        # from via join/append/split, and which operation did it — drives
        # the Dependencies view. Empty for a plain file import or paste.
        self.source_dataset_ids: List[str] = source_dataset_ids or []
        self.source_operation: Optional[str] = source_operation
        # The rest of the recipe for a derived dataset: the operation's
        # parameters (or {"query": ...} for SQL) and, for operations that
        # produce several datasets, which output this one is. None means the
        # recipe is unknown, so the dataset can only be kept as a snapshot.
        self.source_params: Optional[Dict[str, Any]] = source_params
        self.source_output: Optional[str] = source_output
        # Named input slot ("GL", "Vendors") for a dataset that comes from
        # outside the project. Stays fixed when the dataset is renamed, so a
        # workflow can be pointed at next period's file by slot name.
        self.input_slot: Optional[str] = input_slot
        # "input" | "derived" | "snapshot"; None = work it out (recipe_kind()).
        self._recipe_kind: Optional[str] = recipe_kind
        # File fingerprint taken at import: sha256, size, record count, ...
        self.fingerprint: Optional[Dict[str, Any]] = None
        # Safe-import accounting for an input: records in file, loaded,
        # rejected, detected format, column types (ImportReport.to_dict()).
        self.import_report: Optional[Dict[str, Any]] = None
        # Rows the import could not load (line, raw, reason), and the data
        # contract the input is checked against on every refresh.
        self.rejected_rows: Optional[pl.DataFrame] = None
        self.contract: Optional[Dict[str, Any]] = None
        self.metadata: Dict[str, Any] = {
            "created_at": datetime.now().isoformat(),
            "version": "1.0",
            "row_count": len(dataframe) if dataframe is not None else 0,
            "column_count": len(dataframe.columns) if dataframe is not None else 0,
            "columns": list(dataframe.columns) if dataframe is not None else []
        }

    # Operations whose result cannot be reproduced from a recipe.
    NON_REPRODUCIBLE_OPERATIONS = {"ai_agent"}

    def recipe_kind(self) -> str:
        """How this dataset is rebuilt: "input" (read from outside the
        project), "derived" (recomputed from its parent datasets) or
        "snapshot" (a frozen copy, kept as it is)."""
        if self._recipe_kind:
            return self._recipe_kind
        if self.source_operation:
            if self.source_params is not None and not self._non_reproducible(self.source_operation):
                return "derived"
            return "snapshot"
        return "input"

    @classmethod
    def _non_reproducible(cls, op: str) -> bool:
        """AI operations call a language model: re-running one would give a
        different answer (and cost money), so their results stay snapshots."""
        if op in cls.NON_REPRODUCIBLE_OPERATIONS:
            return True
        try:
            from .operation_registry import OPERATION_REGISTRY
            return OPERATION_REGISTRY.get(op, {}).get("category") == "ai"
        except Exception:
            return False

    def set_recipe_kind(self, kind: Optional[str]):
        if kind not in (None, "input", "derived", "snapshot"):
            raise ValueError(f"Unknown recipe kind: {kind}")
        self._recipe_kind = kind

    def set_pipeline(self, pipeline):
        """Set the transformation pipeline for this dataset."""
        self.transformation_pipeline = pipeline

    def get_current_dataframe(self) -> pl.DataFrame:
        """Get the current state of the dataframe after all transformations."""
        if self.transformation_pipeline:
            return self.transformation_pipeline.apply()
        return self.original_dataframe

    def can_refresh(self) -> bool:
        """Whether this dataset has a known source file to refresh from."""
        return bool(self.source_file_path)

    def refresh_from_source(self) -> pl.DataFrame:
        """Re-read this dataset's original file and replay all transformation
        steps against the fresh data — source + steps stay the recipe of
        record, so re-running it
        against updated source data is always possible.

        Raises FileNotFoundError if the source file no longer exists, and
        ValueError if this dataset has no known source (e.g. pasted data).
        """
        if not self.source_file_path:
            raise ValueError(f"Dataset '{self.name}' has no known source file to refresh from.")

        from pathlib import Path
        if not Path(self.source_file_path).exists():
            raise FileNotFoundError(f"Source file not found: {self.source_file_path}")

        from .safe_import import safe_read, SafeImportError
        result = safe_read(self.source_file_path, self.source_sheet_name, contract=self.contract)
        tolerance = int((self.contract or {}).get("reject_tolerance", 0))
        if not result.passes(tolerance):
            r = result.report
            raise SafeImportError(f"Refresh stopped, the data was not changed: {r.file_name}: {r.statement()}"
                                  + ("" if r.contract_passed else " · data contract not met"), result)
        fresh_df = result.frame
        self.import_report = result.report.to_dict()
        self.rejected_rows = result.rejects if result.rejects.height else None
        self.fingerprint = file_fingerprint(self.source_file_path, fresh_df, self.source_sheet_name)

        if self.transformation_pipeline:
            self.transformation_pipeline.refresh_source(fresh_df)
        else:
            self.original_dataframe = fresh_df

        self.metadata["row_count"] = len(fresh_df)
        self.metadata["column_count"] = len(fresh_df.columns)
        self.metadata["columns"] = list(fresh_df.columns)

        return self.get_current_dataframe()

    def duplicate(self, new_name: str = None) -> 'Dataset':
        """Create a duplicate of this dataset with a new name."""
        # Copy the dataframe
        new_dataframe = self.original_dataframe.clone() if self.original_dataframe is not None else None

        # Create new dataset with new ID
        new_dataset = Dataset(
            id=str(uuid.uuid4()),
            name=new_name or f"{self.name} (Copy)",
            dataframe=new_dataframe,
            source_file_path=self.source_file_path,
            source_sheet_name=self.source_sheet_name
        )

        # Copy metadata
        new_dataset.metadata = self.metadata.copy()
        new_dataset.metadata["created_at"] = datetime.now().isoformat()
        new_dataset.metadata["version"] = "1.0"

        # Copy transformation pipeline if present
        if self.transformation_pipeline:
            from .data_processor import TransformationPipeline, TransformationStep

            new_pipeline = TransformationPipeline(new_dataframe)
            # Copy each step
            for step in self.transformation_pipeline.get_steps():
                new_step = TransformationStep(
                    operation_id=step.operation_id,
                    params=step.params.copy(),
                    step_number=step.step_number,
                    enabled=step.enabled
                )
                new_step.created_columns = step.created_columns.copy() if step.created_columns else []
                new_step.timestamp = step.timestamp
                new_pipeline.steps.append(new_step)

            # Copy column tracking
            new_pipeline._column_tracking = self.transformation_pipeline._column_tracking.copy()
            new_dataset.set_pipeline(new_pipeline)

        return new_dataset

    def to_dict(self) -> Dict[str, Any]:
        """Serialize dataset to dictionary."""
        # Get current dataframe state
        current_df = self.get_current_dataframe()

        # Serialize pipeline steps
        pipeline_data = None
        if self.transformation_pipeline:
            pipeline_data = {
                "steps": [
                    {
                        "operation_id": step.operation_id,
                        "params": step.params,
                        "step_number": step.step_number,
                        "created_columns": step.created_columns,
                        "timestamp": step.timestamp.isoformat(),
                        "enabled": step.enabled,
                    }
                    for step in self.transformation_pipeline.get_steps()
                ],
                "column_tracking": self.transformation_pipeline._column_tracking
            }

        return {
            "id": self.id,
            "name": self.name,
            "metadata": self.metadata,
            "pipeline": pipeline_data,
            "source_file_path": self.source_file_path,
            "source_sheet_name": self.source_sheet_name,
            "source_dataset_ids": self.source_dataset_ids,
            "source_operation": self.source_operation,
            "source_params": self.source_params,
            "source_output": self.source_output,
            "input_slot": self.input_slot,
            "recipe_kind": self.recipe_kind(),
            "fingerprint": self.fingerprint,
            "import_report": self.import_report,
            "contract": self.contract,
            # Note: Dataframe is stored separately in the export format
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], dataframe: pl.DataFrame = None) -> 'Dataset':
        """Deserialize dataset from dictionary."""
        dataset = cls(
            id=data["id"],
            name=data["name"],
            dataframe=dataframe,
            source_file_path=data.get("source_file_path"),
            source_sheet_name=data.get("source_sheet_name"),
            source_dataset_ids=data.get("source_dataset_ids"),
            source_operation=data.get("source_operation"),
            source_params=data.get("source_params"),
            source_output=data.get("source_output"),
            input_slot=data.get("input_slot"),
            recipe_kind=data.get("recipe_kind"),
        )
        dataset.fingerprint = data.get("fingerprint")
        dataset.import_report = data.get("import_report")
        dataset.contract = data.get("contract")
        dataset.metadata = data.get("metadata", {})

        # Restore pipeline if present
        pipeline_data = data.get("pipeline")
        if pipeline_data and dataframe is not None:
            from .data_processor import TransformationPipeline, TransformationStep

            pipeline = TransformationPipeline(dataframe)
            for step_data in pipeline_data["steps"]:
                step = TransformationStep(
                    operation_id=step_data["operation_id"],
                    params=step_data["params"],
                    step_number=step_data["step_number"],
                    enabled=step_data.get("enabled", True)
                )
                step.created_columns = step_data.get("created_columns", [])
                step.timestamp = datetime.fromisoformat(step_data["timestamp"])
                pipeline.steps.append(step)

            # Restore column tracking
            pipeline._column_tracking = pipeline_data.get("column_tracking", {})
            dataset.set_pipeline(pipeline)

        return dataset


class Project:
    """Represents a CaatMaster project with multiple datasets and metadata."""

    def __init__(self, id: str = None, name: str = "", description: str = "",
                 client_name: str = None, phase: str = "planning",
                 engagement_type: str = "financial audit", risk_score: int = 5,
                 objectives: str = None):
        self.id = id or str(uuid.uuid4())
        self.name = name
        self.description = description
        self.client_name = client_name
        self.phase = phase
        self.engagement_type = engagement_type
        self.risk_score = risk_score
        self.objectives = objectives
        self.datasets: Dict[str, Dataset] = {}
        # Reusable named values (materiality threshold, period dates,
        # currency, ...) that steps/SQL can reference as {{name}} instead of
        # a hardcoded value — change once here, every step that uses it
        # picks up the new value on next apply().
        self.parameters: Dict[str, Any] = {}
        # Findings carried across runs (core.findings_register).
        self.findings_register: Dict[str, Dict[str, Any]] = {}
        self.metadata: Dict[str, Any] = {
            "created_at": datetime.now().isoformat(),
            "version": "1.0",
            "last_modified": datetime.now().isoformat(),
            "author": "",
            "tags": []
        }

    def add_dataset(self, dataset: Dataset):
        """Add a dataset to the project."""
        self.datasets[dataset.id] = dataset
        self._update_last_modified()

    def remove_dataset(self, dataset_id: str):
        """Remove a dataset from the project."""
        if dataset_id in self.datasets:
            del self.datasets[dataset_id]
            self._update_last_modified()

    def get_dataset(self, dataset_id: str) -> Optional[Dataset]:
        """Get a dataset by ID."""
        return self.datasets.get(dataset_id)

    def list_datasets(self) -> List[Dataset]:
        """Get all datasets in the project."""
        return list(self.datasets.values())

    def _update_last_modified(self):
        """Update the last modified timestamp."""
        self.metadata["last_modified"] = datetime.now().isoformat()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize project to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "client_name": self.client_name,
            "phase": self.phase,
            "engagement_type": self.engagement_type,
            "risk_score": self.risk_score,
            "objectives": self.objectives,
            "metadata": self.metadata,
            "parameters": self.parameters,
            "findings_register": self.findings_register,
            "datasets": {ds_id: ds.to_dict() for ds_id, ds in self.datasets.items()}
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Project':
        """Deserialize project from dictionary."""
        project = cls(
            id=data.get("id"),
            name=data["name"],
            description=data.get("description", ""),
            client_name=data.get("client_name"),
            phase=data.get("phase", "planning"),
            engagement_type=data.get("engagement_type", "financial audit"),
            risk_score=data.get("risk_score", 5),
            objectives=data.get("objectives"),
        )
        project.metadata = data.get("metadata", {})
        project.parameters = data.get("parameters", {})
        project.findings_register = data.get("findings_register", {}) or {}

        # Note: Datasets are loaded separately during import
        return project


class ProjectExporter:
    """Handles project and dataset export/import operations."""

    @staticmethod
    def export_project(project: Project, export_path: str, format: str = "excel+metadata") -> str:
        """
        Export a project with all its datasets and transformation pipelines.

        Args:
            project: The project to export
            export_path: Path where to save the export
            format: Export format ("excel+metadata", "parquet", "json")

        Returns:
            Path to the exported file
        """
        export_path = Path(export_path)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        if format == "excel+metadata":
            return ProjectExporter._export_excel_metadata(project, export_path, timestamp)
        elif format == "parquet":
            return ProjectExporter._export_parquet(project, export_path, timestamp)
        elif format == "json":
            return ProjectExporter._export_json(project, export_path, timestamp)
        else:
            raise ValueError(f"Unsupported export format: {format}")

    @staticmethod
    def _export_excel_metadata(project: Project, export_path: Path, timestamp: str) -> str:
        """Export project as Excel files with embedded metadata."""
        project_dir = export_path / f"{project.name}_{timestamp}"
        project_dir.mkdir(exist_ok=True)

        # Export project metadata
        project_data = project.to_dict()
        with open(project_dir / "project.json", 'w') as f:
            json.dump(project_data, f, indent=2, default=str)

        # Export each dataset
        for dataset in project.list_datasets():
            dataset_name = dataset.name.replace(" ", "_")
            file_path = project_dir / f"{dataset_name}.xlsx"

            # Get current dataframe state
            current_df = dataset.get_current_dataframe()

            # Export to Excel
            current_df.write_excel(str(file_path))

            # Create metadata file for this dataset
            dataset_metadata = dataset.to_dict()
            metadata_path = project_dir / f"{dataset_name}_metadata.json"
            with open(metadata_path, 'w') as f:
                json.dump(dataset_metadata, f, indent=2, default=str)

        # Create a zip archive
        zip_path = export_path / f"{project.name}_{timestamp}.zip"
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file_path in project_dir.rglob('*'):
                if file_path.is_file():
                    zipf.write(file_path, file_path.relative_to(project_dir))

        # Clean up temporary directory
        import shutil
        shutil.rmtree(project_dir)

        return str(zip_path)

    @staticmethod
    def _export_parquet(project: Project, export_path: Path, timestamp: str) -> str:
        """Export project as Parquet files with embedded metadata."""
        project_dir = export_path / f"{project.name}_{timestamp}"
        project_dir.mkdir(exist_ok=True)

        # Export project metadata
        project_data = project.to_dict()
        with open(project_dir / "project.json", 'w') as f:
            json.dump(project_data, f, indent=2, default=str)

        # Export each dataset
        for dataset in project.list_datasets():
            dataset_name = dataset.name.replace(" ", "_")

            # Get current dataframe state
            current_df = dataset.get_current_dataframe()

            # Export to Parquet
            file_path = project_dir / f"{dataset_name}.parquet"
            current_df.write_parquet(str(file_path))

            # Embed metadata in Parquet file (if supported) or separate file
            dataset_metadata = dataset.to_dict()
            metadata_path = project_dir / f"{dataset_name}_metadata.json"
            with open(metadata_path, 'w') as f:
                json.dump(dataset_metadata, f, indent=2, default=str)

        # Create a zip archive
        zip_path = export_path / f"{project.name}_{timestamp}.zip"
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file_path in project_dir.rglob('*'):
                if file_path.is_file():
                    zipf.write(file_path, file_path.relative_to(project_dir))

        # Clean up
        import shutil
        shutil.rmtree(project_dir)

        return str(zip_path)

    @staticmethod
    def _export_json(project: Project, export_path: Path, timestamp: str) -> str:
        """Export project as JSON with embedded data."""
        project_data = project.to_dict()

        # Add dataframe data to JSON (as records)
        for ds_id, dataset in project.datasets.items():
            current_df = dataset.get_current_dataframe()
            if current_df is not None:
                # Convert to list of dicts for JSON serialization
                project_data["datasets"][ds_id]["data"] = current_df.to_dicts()

        file_path = export_path / f"{project.name}_{timestamp}.json"
        with open(file_path, 'w') as f:
            json.dump(project_data, f, indent=2, default=str)

        return str(file_path)

    @staticmethod
    def import_project(import_path: str) -> Project:
        """
        Import a project from an exported file.

        Args:
            import_path: Path to the exported project file

        Returns:
            Loaded Project instance
        """
        import_path = Path(import_path)

        if import_path.suffix == ".zip":
            return ProjectExporter._import_zip_project(import_path)
        elif import_path.suffix == ".json":
            return ProjectExporter._import_json_project(import_path)
        else:
            raise ValueError(f"Unsupported import format: {import_path.suffix}")

    @staticmethod
    def _import_zip_project(zip_path: Path) -> Project:
        """Import project from zip archive."""
        with zipfile.ZipFile(zip_path, 'r') as zipf:
            # Extract to temporary directory
            temp_dir = zip_path.parent / f"temp_import_{zip_path.stem}"
            temp_dir.mkdir(exist_ok=True)

            try:
                zipf.extractall(temp_dir)

                # Load project metadata
                project_file = temp_dir / "project.json"
                if not project_file.exists():
                    raise ValueError("Invalid project archive: missing project.json")

                with open(project_file, 'r') as f:
                    project_data = json.load(f)

                project = Project.from_dict(project_data)

                # Load datasets
                for file_path in temp_dir.glob("*_metadata.json"):
                    dataset_name = file_path.stem.replace("_metadata", "")

                    # Load metadata
                    with open(file_path, 'r') as f:
                        dataset_metadata = json.load(f)

                    # Load data file
                    data_file = temp_dir / f"{dataset_name}.xlsx"
                    if data_file.exists():
                        import io
                        with open(data_file, 'rb') as f:
                            df = pl.read_excel(io.BytesIO(f.read()))
                    else:
                        data_file = temp_dir / f"{dataset_name}.parquet"
                        if data_file.exists():
                            df = pl.read_parquet(str(data_file))
                        else:
                            raise ValueError(f"Data file not found for dataset {dataset_name}")

                    # Create dataset
                    dataset = Dataset.from_dict(dataset_metadata, df)
                    project.add_dataset(dataset)

                return project

            finally:
                # Clean up
                import shutil
                shutil.rmtree(temp_dir)

    @staticmethod
    def _import_json_project(json_path: Path) -> Project:
        """Import project from JSON file."""
        with open(json_path, 'r') as f:
            project_data = json.load(f)

        project = Project.from_dict(project_data)

        # Load datasets from embedded data
        for ds_id, dataset_data in project_data.get("datasets", {}).items():
            data_records = dataset_data.get("data", [])
            if data_records:
                df = pl.DataFrame(data_records)
                dataset = Dataset.from_dict(dataset_data, df)
                project.add_dataset(dataset)

        return project

def file_fingerprint(path: str, df: Optional[pl.DataFrame] = None, sheet: Optional[str] = None) -> Dict[str, Any]:
    """Evidence of exactly which file was loaded: its SHA-256 and size, plus
    (when the loaded frame is given) the rows and columns that came out of it.
    Recorded at import so a run can prove its inputs and spot a changed file."""
    import hashlib
    p = Path(path)
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    fp: Dict[str, Any] = {
        "file_name": p.name,
        "sha256": h.hexdigest(),
        "size_bytes": p.stat().st_size,
        "sheet": sheet,
        "taken_at": datetime.now().isoformat(timespec="seconds"),
    }
    if df is not None:
        fp["rows_loaded"] = df.height
        fp["columns"] = {c: str(t) for c, t in df.schema.items()}
    return fp
