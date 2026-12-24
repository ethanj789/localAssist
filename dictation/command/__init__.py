"""Voice command routing: transcript → classify → extract → act.

Command mode (hold Ctrl+Win+Tab) hands a full transcript to `parse()`, which
returns Commands that `execute()` runs: open an app, open a site, web-search.
"""
