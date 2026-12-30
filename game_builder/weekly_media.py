"""Bounded weekly sheet media policy (not hosted-game import policy)."""
MIB = 1024**2
MAX_MUSIC = 192 * MIB
MAX_FILE = 32 * MIB
MAX_MOVIE = 64 * MIB  # Single optional R3Q2 MP4; existing music cap unchanged.
MAX_EXPORT_META = 30 * MIB
# Only these three extra independent betting/hint sound streams exist in 56C3.
ROULETTE_STREAMS = {"R1Q6H": "af52e49b1c5", "R2Q6H": "b3afa103b03", "R3Q6H": "bc125963e1a"}
ROULETTE_SLOTS = frozenset(k[:-1] for k in ROULETTE_STREAMS)
# Approved 56C3: (group slide index, independent stream). H is host entry here.
WAGER_STREAMS = {'R4Q6': (1, 'e45340e91fb'), 'R4Q6H': (2, '541a1bb7ffd')}
# Unique scoring-slide audio and primary image streams in approved 56C3.
SPECIAL_MUSIC = {'R3Q2': '6612c93b049', 'R3Q4': 'a125c4d0894', 'R4Q2': '25f64d0000d', 'R4Q5': '96fed52d21e'}
SPECIAL_PICTURES = {'R3Q4': 'fc34f84f2f9', 'R4Q5': '778bf75d571'}
