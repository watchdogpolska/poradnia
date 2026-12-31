"""Runs the scenarios one after another and prints what was said when one fails."""

import asyncio
import os
import sys
import traceback

from reader import connect
from scenarios import SCENARIOS


async def main():
    reader = await connect()
    await reader.sign_in("a11y_staff_wsparcie", os.environ["A11Y_SEED_PASSWORD"])
    failed = []
    for scenario in SCENARIOS:
        try:
            await scenario(reader)
        except (AssertionError, RuntimeError):
            failed.append(scenario.__name__)
            traceback.print_exc()
        print("FAILED" if scenario.__name__ in failed else "ok", scenario.__name__)
    sys.exit(f"Failed: {', '.join(failed)}" if failed else 0)


asyncio.run(main())
