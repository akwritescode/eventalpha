"""Refresh the reviewed IWM equity holdings snapshot."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from eventalpha.marketdata.iwm import FILENAME, SOURCE, parse_holdings


def main() -> None:
    response = httpx.get(SOURCE, timeout=30, follow_redirects=True)
    response.raise_for_status()
    snapshot = parse_holdings(response.text)
    path = Path(__file__).resolve().parents[1] / "config" / FILENAME
    path.write_text(
        json.dumps(
            {
                "as_of": snapshot.as_of.isoformat(),
                "observed_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
                "source": SOURCE,
                "symbols": snapshot.all_symbols(),
            },
            indent=2,
        )
        + "\n"
    )
    print(f"{len(snapshot.all_symbols())} equity symbols as of {snapshot.as_of.date()}")


if __name__ == "__main__":
    main()
