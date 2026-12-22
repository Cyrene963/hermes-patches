"""Shared limits and model identifiers for this release's native profile."""

SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"

# Include the header, record identifiers and separators in the byte limit.
MAX_HITS = 3
MAX_BYTES = 640
DEEP_HITS = 4
DEEP_BYTES = 1536

# The quoted sources array has a separate limit from the current message.
REVIEW_HITS = 5
REVIEW_BYTES = 1650
