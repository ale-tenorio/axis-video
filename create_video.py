"""Deprecated entry point -- kept so existing shortcuts keep working.

The recorder now lives in the `axisvideo` package. Run it with:

    record-run          (after `pip install -e .`)
    python -m axisvideo.main
"""

from axisvideo.main import main

if __name__ == "__main__":
    main()
