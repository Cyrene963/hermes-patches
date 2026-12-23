"""Short help for reviewed built-ins. Changed/custom descriptions pass through."""

from hashlib import sha256

# Checked against v1.0.7 and v1.0.8. Keep safety, preconditions, units, formats
# and all parameter schemas. Never rewrite a tool solely because its name matches.
HELP = {
    "patch": (
        "38a7265c71ae740b",
        "Prefer over sed/awk. Replace a unique string (fuzzy whitespace matching) or send only a V4A patch for bulk edits, adds, deletes and moves. Returns diff and syntax checks.",
    ),
    "read_file": (
        "0994393fbdfc8411",
        "Prefer over shell reads/listings. Lists directories or returns LINE_NUM|CONTENT. Resume truncation at next_offset. Extracts notebooks, Office, text PDF, OpenDocument, RTF, EPUB and SQLite previews. No binary files. For images use vision_analyze when available.",
    ),
    "search_files": (
        "13363b76d7ea88a1",
        "Prefer over shell grep/find. Search content or filenames.",
    ),
    "terminal": (
        "0f85ffb3dfb6ec3f",
        "Run commands in the specified environment. Environment and cwd persist. Trust returned cwd. Full output saved when truncated. Never pipe to head/tail just to shorten. Use foreground for waits including sleep. Health-check servers separately. Manage jobs with process_manage. Always use file tools to read, search and edit text.",
    ),
    "write_file": (
        "fc45db862809c136",
        "OVERWRITES entire file, creating parents. Prefer patch for edits. Use instead of shell writes. Existing file requires current full read/write in this task. If refused, read_file, merge, retry. Automatic syntax checks report new errors only. verified=true confirms on-disk hash. Skip redundant re-read.",
    ),
}


def compact(tools):
    if not isinstance(tools, list):
        return tools
    result = []
    for tool in tools:
        if (
            isinstance(tool, dict)
            and tool.get("type") == "function"
            and isinstance(tool.get("name"), str)
            and tool["name"] in HELP
            and isinstance(tool.get("description"), str)
        ):
            digest, help_text = HELP[tool["name"]]
            if sha256(tool["description"].encode()).hexdigest()[:16] == digest:
                tool = {**tool, "description": help_text}
        result.append(tool)
    return result
