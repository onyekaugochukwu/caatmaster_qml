"""Entry point for the packaged app (PyInstaller) and for `python run_caatmaster.py`.

The same program is built twice: CaatMaster.exe (the desktop app, no
console) and caatmaster.com (the console `caatmaster` command). A first
argument that is a command (run, inspect, ...) goes to the command line."""
import sys

CLI_COMMANDS = {"run", "inspect", "export-workflow", "version", "-h", "--help"}

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        from caatmaster.cli import main as cli_main
        sys.exit(cli_main(sys.argv[1:]))
    from app.main import main
    sys.exit(main())
