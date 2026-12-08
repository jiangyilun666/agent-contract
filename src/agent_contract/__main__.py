"""Allow ``python -m agent_contract`` to behave like the console script."""

from .cli import main

raise SystemExit(main())
