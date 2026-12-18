"""Bounded weekly sheet media policy (not hosted-game import policy)."""
MIB = 1024**2
MAX_MUSIC = 192 * MIB
MAX_FILE = 32 * MIB
MAX_EXPORT_META = 30 * MIB
# Only these three extra independent betting/hint sound streams exist in 56C3.
ROULETTE_STREAMS = {"R1Q6H": "af52e49b1c5", "R2Q6H": "b3afa103b03", "R3Q6H": "bc125963e1a"}
ROULETTE_SLOTS = frozenset(k[:-1] for k in ROULETTE_STREAMS)
