"""Package __main__ entry point."""

from pkg.cli import run_cli


def main() -> str:
    return run_cli()


if __name__ == "__main__":
    main()
