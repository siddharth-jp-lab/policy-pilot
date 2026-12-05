"""PolicyPilot: cited, date-aware answers on Reg E / Reg Z dispute rules."""

__version__ = "0.1.0"


def main() -> None:
    from policy_pilot.cli import main as cli_main

    cli_main()
