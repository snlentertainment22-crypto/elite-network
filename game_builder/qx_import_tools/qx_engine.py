import struct
import re
import secrets
import io
import zlib
import math
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter
from pathlib import Path

CFB_FREE = 0xFFFFFFFF
CFB_END = 0xFFFFFFFE

# Checkpoint 6.8 is mapped to Lucas's FINAL MASTER UPDATED CONVERTER TEMPLATE.
# This is the Sept. 13 master after the rules-slide edits and removal of the R4Q4 picture/frame object.
TITLE_STARTS = {
    'R1Q1': 81641, 'R1Q2': 83296, 'R1Q3': 84324, 'R1Q4': 85322, 'R1Q5': 86338, 'R1Q6': 87369,
    'R2Q1': 89021, 'R2Q2': 90103, 'R2Q3': 91131, 'R2Q4': 92185, 'R2Q5': 93138, 'R2Q6': 94226,
    'R3Q1': 95825, 'R3Q2': 96835, 'R3Q3': 99330, 'R3Q4': 100360, 'R3Q5': 101331, 'R3Q6': 102416,
    'R4Q1': 104059, 'R4Q2': 105102, 'R4Q3': 106110, 'R4Q4': 107133, 'R4Q5': 108143, 'R4Q6': 109232,
}

QUESTION_STARTS = {
    'R1Q1': 82037, 'R1Q2': 83685, 'R1Q3': 84719, 'R1Q4': 85714, 'R1Q5': 86747, 'R1Q6': 88352,
    'R2Q1': 89405, 'R2Q2': 90500, 'R2Q3': 91538, 'R2Q4': 92568, 'R2Q5': 93559, 'R2Q6': 95195,
    'R3Q1': 96216, 'R3Q2': 98725, 'R3Q3': 99727, 'R3Q4': 100775, 'R3Q5': 101744, 'R3Q6': 103356,
    'R4Q1': 104462, 'R4Q2': 105497, 'R4Q3': 106506, 'R4Q4': 107526, 'R4Q5': 108561, 'R4Q6': 109651,
}

NOTE_STARTS = {
    'R1Q1': 15590, 'R1Q2': 17305, 'R1Q3': 19020, 'R1Q4': 20735, 'R1Q5': 22736, 'R1Q6': 26131,
    'R2Q1': 27846, 'R2Q2': 29561, 'R2Q3': 31276, 'R2Q4': 33036, 'R2Q5': 35037, 'R2Q6': 38439,
    'R3Q1': 40290, 'R3Q2': 43308, 'R3Q3': 45061, 'R3Q4': 47197, 'R3Q5': 49487, 'R3Q6': 52935,
    'R4Q1': 54650, 'R4Q2': 56365, 'R4Q3': 58220, 'R4Q4': 59935, 'R4Q5': 61867,
}

ANSWER_STARTS = {
    'R1Q1': [126442, 126641, 126841, 127040],
    'R1Q2': [130027, 130224, 130424, 130628],
    'R1Q3': [133499, 133698, 133898, 134102],
    'R1Q4': [136983, 137200, 137431, 137648],
    'R1Q5': [140554, 140758, 140964, 141176],
    'R1Q6': [145822, 146025, 146223, 146426],
    'R2Q1': [149311, 149513, 149726, 149935],
    'R2Q2': [152813, 153019, 153225, 153431],
    'R2Q3': [156318, 156517, 156717, 156921],
    'R2Q4': [159794, 159991, 160188, 160385],
    'R2Q5': [163270, 163470, 163673, 163873],
    'R2Q6': [168522, 168727, 168939, 169147],
    'R3Q1': [172035, 172241, 172441, 172648],
    'R3Q2': [177340, 177550, 177752, 177956],
    'R3Q3': [180830, 181039, 181246, 181453],
    'R3Q4': [184353, 184556, 184763, 184970],
    'R3Q5': [187862, 188069, 188276, 188490],
    'R3Q6': [193152, 193358, 193567, 193773],
    'R4Q1': [196662, 196862, 197061, 197262, 197470, 197677],
    'R4Q2': [200148, 200352, 200557, 200768, 200973, 201176],
    'R4Q3': [203658, 203864, 204070, 204281, 204491, 204697],
    'R4Q4': [207165, 207373, 207583, 207786, 207992, 208198],
    'R4Q5': [210696, 210901, 211109, 211317, 211518, 211720],
}

KEY_OFFSETS = {
    'R1Q1': 15966, 'R1Q2': 17681, 'R1Q3': 19396, 'R1Q4': 21111, 'R1Q5': 23112, 'R1Q6': 26507,
    'R2Q1': 28222, 'R2Q2': 29937, 'R2Q3': 31652, 'R2Q4': 33412, 'R2Q5': 35413, 'R2Q6': 38815,
    'R3Q1': 40666, 'R3Q2': 43722, 'R3Q3': 45437, 'R3Q4': 47891, 'R3Q5': 49863, 'R3Q6': 53311,
    'R4Q1': 55026, 'R4Q2': 56858, 'R4Q3': 58596, 'R4Q4': 60304, 'R4Q5': 62654,
}

# These slots may be intentionally blank in the weekly importer because the
# host finishes their media/question setup manually in QuizXpress. A slot is
# treated as special only when the imported row marks it ``special``; if Lucas
# supplies a full question/answers in one of these rows, it is exported normally.
MANUAL_CAPABLE_SLOTS = {"R3Q2", "R3Q4", "R4Q2", "R4Q5"}

SPECIAL_SLOT_PLACEHOLDERS = {
    "R3Q2": {
        "category": "Big Screen Scene",
        "question": "MANUAL UPDATE REQUIRED - ADD THIS WEEK'S MOVIE CLIP QUESTION",
        "answers": ["UPDATE A", "UPDATE B", "UPDATE C", "UPDATE D"],
    },
    "R3Q4": {
        "category": "(Fill In Category)",
        "question": "MANUAL UPDATE REQUIRED - ADD THIS WEEK'S PICTURE EFFECT QUESTION",
        "answers": ["UPDATE A", "UPDATE B", "UPDATE C", "UPDATE D"],
    },
    "R4Q2": {
        "category": "What's That Song?",
        "question": "MANUAL UPDATE REQUIRED - ADD THIS WEEK'S SONG QUESTION",
        "answers": ["UPDATE A", "UPDATE B", "UPDATE C", "UPDATE D", "UPDATE E", "UPDATE F"],
    },
    "R4Q5": {
        "category": "(Fill In Category)",
        "question": "MANUAL UPDATE REQUIRED - ADD THIS WEEK'S IMAGE QUESTION",
        "answers": ["UPDATE A", "UPDATE B", "UPDATE C", "UPDATE D", "UPDATE E", "UPDATE F"],
    },
}

ROULETTE_HINT_STARTS = {
    'R1Q6': 87874, 'R2Q6': 94733, 'R3Q6': 102925,
}



# The main question/timer MP3 stream for each Elite slot in the proven
# 8.31.26 QX template. Roulette's second/main question audio is used here;
# the separate Roulette hint-stage song is left untouched for now.
MAIN_AUDIO_STREAMS = {
    "R1Q1": "9aadde9de30",
    "R1Q2": "2de8aab6ed6",
    "R1Q3": "c6a004cbda8",
    "R1Q4": "f2dc345d134",
    "R1Q5": "b92f83e137c",
    "R1Q6": "0cf8dc7bc9f",

    "R2Q1": "9478bbbfe00",
    "R2Q2": "814782e6923",
    "R2Q3": "9f2478f3baa",
    "R2Q4": "e9664ee8338",
    "R2Q5": "6e5de827b53",
    "R2Q6": "ab0af322fd5",

    "R3Q1": "1dc6522bb14",
    "R3Q2": "6612c93b049",
    "R3Q3": "6fa6a578dcb",
    "R3Q4": "a125c4d0894",
    "R3Q5": "03cd001d5a5",
    "R3Q6": "6709d32f809",

    "R4Q1": "7d6ddaf004c",
    # R4Q2 has a separate song-clue audio stream plus its normal timer audio.
    # This optional Review MP3 replaces the normal timer/question audio only.
    "R4Q2": "9c728948b52",
    "R4Q3": "ba333509a8b",
    "R4Q4": "96fed52d21e",
    "R4Q5": "e45340e91fb",
    "R4Q6": "541a1bb7ffd",
}

# Visible local sound-path strings inside the slides stream.
# Updating these is cosmetic/editor-friendly; playback portability comes
# from the embedded MP3 stream above.
AUDIO_PATH_STARTS = {
    'R1Q1': 83069, 'R1Q2': 84102, 'R1Q3': 85095, 'R1Q4': 86116, 'R1Q5': 87147, 'R1Q6': 88790,
    'R2Q1': 89833, 'R2Q2': 90934, 'R2Q3': 91907, 'R2Q4': 92922, 'R2Q5': 94012, 'R2Q6': 95603,
    'R3Q1': 96616, 'R3Q2': 99101, 'R3Q3': 100141, 'R3Q4': 101142, 'R3Q5': 102205, 'R3Q6': 103830,
    'R4Q1': 104871, 'R4Q2': 105878, 'R4Q3': 106933, 'R4Q4': 107930, 'R4Q5': 108933, 'R4Q6': 110053,
}

WAGER_HOST_NOTE_START = 65495
WAGER_FACT_NOTE_START = 66843
WAGER_REVEAL_START = 111259


def parse_cfb(path):
    data = bytearray(Path(path).read_bytes())
    if data[:8] != bytes.fromhex("D0CF11E0A1B11AE1"):
        raise ValueError("Selected file is not a valid QX/CFB file.")

    sec_size = 1 << struct.unpack_from("<H", data, 30)[0]
    num_fat = struct.unpack_from("<I", data, 44)[0]
    first_dir = struct.unpack_from("<I", data, 48)[0]
    first_difat = struct.unpack_from("<I", data, 68)[0]
    num_difat = struct.unpack_from("<I", data, 72)[0]

    difat = list(struct.unpack_from("<109I", data, 76))
    fat_sids = [sid for sid in difat if sid != CFB_FREE]

    sid = first_difat
    for _ in range(num_difat):
        off = (sid + 1) * sec_size
        vals = list(struct.unpack_from(f"<{sec_size // 4}I", data, off))
        fat_sids.extend(x for x in vals[:-1] if x != CFB_FREE)
        sid = vals[-1]

    fat_sids = fat_sids[:num_fat]
    fat = []
    for fsid in fat_sids:
        off = (fsid + 1) * sec_size
        fat.extend(struct.unpack_from(f"<{sec_size // 4}I", data, off))

    def chain(start):
        out = []
        seen = set()
        sid = start
        while sid not in (CFB_END, CFB_FREE) and sid < 0xFFFFFFF0:
            if sid in seen:
                raise ValueError("CFB chain loop.")
            seen.add(sid)
            out.append(sid)
            sid = fat[sid]
        return out

    dbytes = b"".join(
        data[(sid + 1) * sec_size:(sid + 2) * sec_size]
        for sid in chain(first_dir)
    )

    entries = []
    for off in range(0, len(dbytes), 128):
        ent = dbytes[off:off + 128]
        if len(ent) < 128:
            break
        nlen = struct.unpack_from("<H", ent, 64)[0]
        name = ent[:max(0, nlen - 2)].decode("utf-16le", "ignore") if nlen >= 2 else ""
        typ = ent[66]
        start = struct.unpack_from("<I", ent, 116)[0]
        size = struct.unpack_from("<Q", ent, 120)[0]
        entries.append((off // 128, name, typ, start, size))

    return data, sec_size, entries, chain


def extract_stream(path, name):
    data, ss, entries, chain = parse_cfb(path)
    hits = [e for e in entries if e[1].lower() == name.lower()]
    if len(hits) != 1:
        raise ValueError(f"{name} stream not found exactly once.")
    _, _, _, start, size = hits[0]
    if size < 4096:
        raise NotImplementedError("Mini-stream unsupported.")
    return bytes(
        b"".join(data[(s + 1) * ss:(s + 2) * ss] for s in chain(start))[:size]
    )


def replace_stream_same_size(src, dst, name, newbytes):
    data, ss, entries, chain = parse_cfb(src)
    hit = [e for e in entries if e[1].lower() == name.lower()][0]
    _, _, _, start, size = hit

    if len(newbytes) != size:
        raise ValueError("Internal slides stream size changed.")

    pos = 0
    for sid in chain(start):
        if pos >= size:
            break
        n = min(ss, size - pos)
        off = (sid + 1) * ss
        data[off:off + n] = newbytes[pos:pos + n]
        pos += n

    Path(dst).write_bytes(data)



def _cfb_fat_details(path):
    data = bytearray(Path(path).read_bytes())
    if data[:8] != bytes.fromhex("D0CF11E0A1B11AE1"):
        raise ValueError("Selected file is not a valid QX/CFB file.")

    sec_size = 1 << struct.unpack_from("<H", data, 30)[0]
    num_fat = struct.unpack_from("<I", data, 44)[0]
    first_dir = struct.unpack_from("<I", data, 48)[0]
    first_difat = struct.unpack_from("<I", data, 68)[0]
    num_difat = struct.unpack_from("<I", data, 72)[0]

    difat = list(struct.unpack_from("<109I", data, 76))
    fat_sids = [sid for sid in difat if sid != CFB_FREE]

    sid = first_difat
    for _ in range(num_difat):
        off = (sid + 1) * sec_size
        vals = list(struct.unpack_from(f"<{sec_size // 4}I", data, off))
        fat_sids.extend(x for x in vals[:-1] if x != CFB_FREE)
        sid = vals[-1]

    fat_sids = fat_sids[:num_fat]

    fat = []
    for fsid in fat_sids:
        off = (fsid + 1) * sec_size
        fat.extend(struct.unpack_from(f"<{sec_size // 4}I", data, off))

    def chain(start):
        out = []
        seen = set()
        sid = start
        while sid not in (CFB_END, CFB_FREE) and sid < 0xFFFFFFF0:
            if sid in seen:
                raise ValueError("CFB chain loop.")
            seen.add(sid)
            out.append(sid)
            sid = fat[sid]
        return out

    dir_chain = chain(first_dir)
    dir_bytes = b"".join(
        data[(sid + 1) * sec_size:(sid + 2) * sec_size]
        for sid in dir_chain
    )

    entries = []
    for off in range(0, len(dir_bytes), 128):
        ent = dir_bytes[off:off + 128]
        if len(ent) < 128:
            break
        nlen = struct.unpack_from("<H", ent, 64)[0]
        name = (
            ent[:max(0, nlen - 2)].decode("utf-16le", "ignore")
            if nlen >= 2 else ""
        )
        typ = ent[66]
        start = struct.unpack_from("<I", ent, 116)[0]
        size = struct.unpack_from("<Q", ent, 120)[0]
        entries.append((off // 128, name, typ, start, size))

    return data, sec_size, fat_sids, fat, chain, dir_chain, entries


def _set_fat_entry(data, sec_size, fat_sids, sector_id, value):
    per_fat_sector = sec_size // 4
    fat_sector_index = sector_id // per_fat_sector
    entry_index = sector_id % per_fat_sector

    if fat_sector_index >= len(fat_sids):
        raise ValueError("QX FAT capacity was exceeded.")

    fat_sector_id = fat_sids[fat_sector_index]
    offset = (
        (fat_sector_id + 1) * sec_size
        + entry_index * 4
    )
    struct.pack_into("<I", data, offset, value)


def replace_stream_resized_in_place(path, stream_name, newbytes):
    """
    Resize an existing regular-FAT stream without growing the QX container.

    Old weekly pictures are first shrunk to tiny transparent PNGs, creating
    free CFB sectors. Optional MP3s may then reuse those free sectors if the
    selected file is larger than the template's old embedded MP3.

    If there is not enough freed space, export stops safely and the user can
    clear that optional MP3 and add it manually in QuizXpress.
    """
    path = Path(path)
    (
        data, sec_size, fat_sids, fat, chain,
        dir_chain, entries
    ) = _cfb_fat_details(path)

    hits = [e for e in entries if e[1] == stream_name]
    if len(hits) != 1:
        raise ValueError(
            f"Could not uniquely locate embedded QX media stream {stream_name}."
        )

    entry_index, _, typ, start, old_size = hits[0]

    if typ != 2 or old_size < 4096:
        raise ValueError(
            f"Embedded QX media stream {stream_name} is not a regular media stream."
        )

    old_chain = chain(start)
    if not old_chain:
        raise ValueError(f"Embedded QX media stream {stream_name} has no sector chain.")

    # Keep all rewritten streams at >=4096 bytes so QuizXpress continues to
    # treat them as normal FAT streams instead of MiniFAT streams.
    if len(newbytes) < 4096:
        raise ValueError(
            f"Internal media rewrite for {stream_name} was below the 4096-byte CFB cutoff."
        )

    needed = math.ceil(len(newbytes) / sec_size)

    if needed <= len(old_chain):
        use_chain = old_chain[:needed]
    else:
        total_existing_sectors = (len(data) // sec_size) - 1
        free_sectors = [
            i for i in range(total_existing_sectors)
            if i < len(fat) and fat[i] == CFB_FREE
        ]
        extra_needed = needed - len(old_chain)

        if len(free_sectors) < extra_needed:
            available_extra = len(free_sectors) * sec_size
            needed_extra = extra_needed * sec_size
            raise ValueError(
                f"Selected MP3 needs about {needed_extra / (1024*1024):.2f} MB "
                f"more embedded space than this QX currently has, but only "
                f"{available_extra / (1024*1024):.2f} MB is free after old-image cleanup. "
                f"Clear this optional MP3 in Review and add it manually in QuizXpress, "
                f"or choose a smaller MP3."
            )

        use_chain = old_chain + free_sectors[:extra_needed]

    # Link the sectors used by the resized stream.
    for i, sid in enumerate(use_chain):
        next_value = CFB_END if i == len(use_chain) - 1 else use_chain[i + 1]
        _set_fat_entry(data, sec_size, fat_sids, sid, next_value)

    # Free any old sectors no longer needed.
    for sid in old_chain[needed:]:
        _set_fat_entry(data, sec_size, fat_sids, sid, CFB_FREE)

    # Write the new stream bytes.
    pos = 0
    for sid in use_chain:
        off = (sid + 1) * sec_size
        chunk = newbytes[pos:pos + sec_size]
        data[off:off + len(chunk)] = chunk

        if len(chunk) < sec_size:
            data[off + len(chunk):off + sec_size] = (
                b"\x00" * (sec_size - len(chunk))
            )

        pos += len(chunk)

    # Update stream size in the directory entry.
    directory_byte_index = entry_index * 128
    directory_sector_index = directory_byte_index // sec_size
    within_directory_sector = directory_byte_index % sec_size

    if directory_sector_index >= len(dir_chain):
        raise ValueError("Could not update the QX media directory entry.")

    directory_file_offset = (
        (dir_chain[directory_sector_index] + 1) * sec_size
        + within_directory_sector
        + 120
    )
    struct.pack_into("<Q", data, directory_file_offset, len(newbytes))

    path.write_bytes(data)



def embed_selected_mp3s(qx_path, rowmap):
    embedded = []

    for slot, row in rowmap.items():
        selected = (row.get("mp3_path") or "").strip()
        if not selected:
            continue

        path = Path(selected)

        if not path.is_file():
            raise ValueError(
                f"{slot}: selected MP3 was not found:\n{path}"
            )

        if path.suffix.lower() != ".mp3":
            raise ValueError(f"{slot}: selected audio must be an .mp3 file.")

        mp3 = path.read_bytes()

        if not (
            mp3.startswith(b"ID3")
            or mp3[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
        ):
            raise ValueError(f"{slot}: selected file does not look like a valid MP3.")

        stream_name = MAIN_AUDIO_STREAMS.get(slot)
        if not stream_name:
            raise ValueError(f"{slot}: no embedded timer-audio slot is mapped yet.")

        try:
            replace_stream_resized_in_place(
                qx_path,
                stream_name,
                mp3,
            )
        except ValueError as exc:
            raise ValueError(f"{slot}: {exc}")

        # Verify the embedded file bytes really landed in the exported QX.
        verify = extract_stream(qx_path, stream_name)
        if verify != mp3:
            raise ValueError(f"{slot}: embedded MP3 verification failed.")

        embedded.append(
            {
                "slot": slot,
                "filename": path.name,
                "bytes": len(mp3),
                "stream": stream_name,
            }
        )

    return embedded



def decode7(data, pos):
    value = 0
    shift = 0
    n = 0
    while True:
        if pos + n >= len(data) or n > 4:
            raise ValueError("Bad 7-bit length.")
        b = data[pos + n]
        value |= (b & 0x7F) << shift
        n += 1
        if b < 0x80:
            return value, n
        shift += 7


def enc7(n):
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def payload(text):
    b = text.encode("utf-8")
    return enc7(len(b)) + b


def string_records(data):
    recs = []
    i = 0
    while i < len(data) - 6:
        if data[i] != 0x06:
            i += 1
            continue
        try:
            length, n = decode7(data, i + 5)
            start = i + 5 + n
            end = start + length
            if end > len(data):
                i += 1
                continue
            text = data[start:end].decode("utf-8")
            if "\x00" in text:
                i += 1
                continue
            recs.append({
                "rec": i,
                "prefix": i + 5,
                "start": start,
                "end": end,
                "text": text,
            })
            i = end
        except Exception:
            i += 1
    return recs


def _generate_balanced_key(source_letters, alphabet):
    """
    Generate a not-obvious answer-letter pattern while guaranteeing
    that no exported slot keeps the same correct letter as the source game.
    """
    rng = secrets.SystemRandom()
    counts = {c: 0 for c in alphabet}
    result = []
    previous = None

    for src in source_letters:
        candidates = [c for c in alphabet if c != src]
        minimum = min(counts[c] for c in candidates)
        candidates = [c for c in candidates if counts[c] == minimum]

        if previous in candidates and len(candidates) > 1:
            candidates = [c for c in candidates if c != previous]

        chosen = rng.choice(candidates)
        counts[chosen] += 1
        result.append(chosen)
        previous = chosen

    return result


def _host_only(old_note):
    if "\r\n\r\n" in old_note:
        return old_note.split("\r\n\r\n", 1)[0]
    return old_note


def _find_exact_record(recs, text, label):
    hits = [r for r in recs if r["text"] == text]
    if len(hits) != 1:
        raise ValueError(f"Could not uniquely locate {label} in the QX template.")
    return hits[0]


def _balance_replacements(replacements, padding_record):
    """
    The current safe QX writer deliberately keeps the CFB slides stream
    exactly the same byte size. Removed weekly notes normally give us
    plenty of spare room for longer new questions.

    Invisible spaces are stored in an editor-note record to consume any
    remaining unused bytes without changing game presentation.
    """
    replacements = list(replacements)

    # Replace the padding record with a blank note first.
    replacements.append(
        (padding_record["prefix"], padding_record["end"], payload(""), "internal padding")
    )

    base_delta = sum(len(nb) - (e - s) for s, e, nb, _ in replacements)

    if base_delta > 0:
        raise ValueError(
            f"The new game content is {base_delta} bytes larger than the safe template storage. "
            "This is unusual because old weekly notes normally create plenty of room. "
            "Do not export this game yet."
        )

    blank_payload = payload("")
    target_pad = None

    # The encoded length prefix can itself grow by a byte, so solve the
    # exact size rather than assuming pad == -delta.
    approximate = max(0, -base_delta)
    low = max(0, approximate - 32)
    high = approximate + 128

    for spaces in range(low, high + 1):
        test_payload = payload(" " * spaces)
        final_delta = base_delta + (len(test_payload) - len(blank_payload))
        if final_delta == 0:
            target_pad = spaces
            break

    if target_pad is None:
        for spaces in range(0, 20000):
            test_payload = payload(" " * spaces)
            final_delta = base_delta + (len(test_payload) - len(blank_payload))
            if final_delta == 0:
                target_pad = spaces
                break

    if target_pad is None:
        raise ValueError("Could not safely balance the internal QX stream size.")

    for i, (s, e, nb, label) in enumerate(replacements):
        if label == "internal padding":
            replacements[i] = (s, e, payload(" " * target_pad), label)
            break

    final_delta = sum(len(nb) - (e - s) for s, e, nb, _ in replacements)
    if final_delta != 0:
        raise ValueError(f"Internal QX length balancing failed: {final_delta}")

    return replacements



# Thumbnail positions are zero-based and follow the 60-slide order in the
# final MASTER UPDATED CONVERTER TEMPLATE used by Checkpoint 6.8.
CATEGORY_THUMBS = {
    "R1Q1": 6,  "R1Q2": 8,  "R1Q3": 10, "R1Q4": 12, "R1Q5": 14, "R1Q6": 16,
    "R2Q1": 19, "R2Q2": 21, "R2Q3": 23, "R2Q4": 25, "R2Q5": 27, "R2Q6": 29,
    "R3Q1": 32, "R3Q2": 34, "R3Q3": 37, "R3Q4": 39, "R3Q5": 41, "R3Q6": 43,
    "R4Q1": 46, "R4Q2": 48, "R4Q3": 50, "R4Q4": 52, "R4Q5": 54, "R4Q6": 56,
}

QUESTION_THUMBS = {
    "R1Q1": 7,  "R1Q2": 9,  "R1Q3": 11, "R1Q4": 13, "R1Q5": 15, "R1Q6": 18,
    "R2Q1": 20, "R2Q2": 22, "R2Q3": 24, "R2Q4": 26, "R2Q5": 28, "R2Q6": 31,
    "R3Q1": 33, "R3Q2": 36, "R3Q3": 38, "R3Q4": 40, "R3Q5": 42, "R3Q6": 45,
    "R4Q1": 47, "R4Q2": 49, "R4Q3": 51, "R4Q4": 53, "R4Q5": 55, "R4Q6": 57,
}

ROULETTE_THUMBS = {
    "R1Q6": 17,
    "R2Q6": 30,
    "R3Q6": 44,
}

# R4Q6 slide 59 is the static "host entering answers" screen and stays
# untouched. Slide 60 is the answer reveal.
WAGER_REVEAL_THUMB = 59


def _thumbnail_png_ranges(blob):
    sig = b"\x89PNG\r\n\x1a\n"
    result = []
    pos = 0

    while True:
        start = blob.find(sig, pos)
        if start < 0:
            break

        p = start + 8
        end = None

        while p + 12 <= len(blob):
            length = struct.unpack(">I", blob[p:p + 4])[0]
            chunk_type = blob[p + 4:p + 8]
            chunk_end = p + 12 + length

            if chunk_end > len(blob):
                raise ValueError("Corrupt thumbnail PNG inside QX.")

            p = chunk_end

            if chunk_type == b"IEND":
                end = p
                break

        if end is None:
            raise ValueError("Could not locate the end of a thumbnail PNG.")

        result.append((start, end))
        pos = end

    if len(result) != 60:
        raise ValueError(
            f"Expected 60 QuizXpress thumbnails but found {len(result)}. "
            "The selected QX does not match the proven Elite template."
        )

    return result


def _font(size, bold=False):
    candidates = []

    if bold:
        candidates.extend([
            # Tahoma/Verdana stay clearer at the very small sizes used by
            # QuizXpress's fixed 160x90 thumbnail cache.
            r"C:\Windows\Fonts\tahomabd.ttf",
            r"C:\Windows\Fonts\verdanab.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "DejaVuSans-Bold.ttf",
        ])
    else:
        candidates.extend([
            r"C:\Windows\Fonts\tahoma.ttf",
            r"C:\Windows\Fonts\verdana.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "DejaVuSans.ttf",
        ])

    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            pass

    return ImageFont.load_default()


def _wrap_pixels(draw, text, font, max_width, max_lines):
    words = (text or "").split()

    if not words:
        return []

    lines = []
    current = ""

    for word in words:
        test = word if not current else current + " " + word
        box = draw.textbbox((0, 0), test, font=font)
        width = box[2] - box[0]

        if width <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
                if len(lines) >= max_lines:
                    break
            current = word

    if current and len(lines) < max_lines:
        lines.append(current)

    if len(lines) == max_lines:
        # Add a small visual truncation cue if text clearly overflowed.
        joined = " ".join(lines)
        if len(joined) < len(text.strip()):
            last = lines[-1]
            while last and draw.textbbox(
                (0, 0), last + "…", font=font
            )[2] > max_width:
                last = last[:-1]
            lines[-1] = last.rstrip() + "…"

    return lines


def _png_with_exact_size(image, target_size):
    """
    Save a valid PNG whose byte length exactly matches the old QuizXpress
    thumbnail so the BinaryFormatter stream can be patched safely in-place.
    """
    raw = None

    for level in (9, 8, 7, 6, 5, 4, 3, 2, 1):
        buf = io.BytesIO()
        image.save(buf, format="PNG", compress_level=level)
        candidate = buf.getvalue()

        if len(candidate) == target_size:
            return candidate

        if len(candidate) <= target_size - 12:
            raw = candidate
            break

    if raw is None:
        raise ValueError(
            f"Could not compress a generated thumbnail below its safe "
            f"{target_size}-byte storage size."
        )

    difference = target_size - len(raw)
    data_len = difference - 12

    if data_len < 0:
        raise ValueError("Thumbnail padding calculation failed.")

    # Valid ancillary private PNG chunk. QuizXpress/Pillow ignore it.
    chunk_type = b"eLIT"
    chunk_data = b"\x00" * data_len
    crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
    chunk = (
        struct.pack(">I", data_len)
        + chunk_type
        + chunk_data
        + struct.pack(">I", crc)
    )

    iend = raw.rfind(b"\x00\x00\x00\x00IEND")
    if iend < 0:
        raise ValueError("Generated PNG has no IEND chunk.")

    padded = raw[:iend] + chunk + raw[iend:]

    if len(padded) != target_size:
        raise ValueError("Generated thumbnail did not reach exact safe size.")

    return padded


def _soft_erase_thumbnail_region(image, box, blur_radius=5):
    """
    Remove old tiny thumbnail text without painting an obvious black card.

    Pixelating first destroys letter shapes, then a Gaussian blur blends the
    region back into the existing Elite background colors/design.
    """
    left, top, right, bottom = box
    crop = image.crop(box).convert("RGBA")
    width = max(1, right - left)
    height = max(1, bottom - top)

    tiny_w = max(3, width // 14)
    tiny_h = max(3, height // 10)

    crop = crop.resize(
        (tiny_w, tiny_h),
        Image.Resampling.BILINEAR,
    )
    crop = crop.resize(
        (width, height),
        Image.Resampling.BILINEAR,
    )
    crop = crop.filter(
        ImageFilter.GaussianBlur(blur_radius)
    )

    image.paste(crop, (left, top))


def _replace_thumbnail_picture_area(image, box):
    """
    Hide last week's weekly picture using nearby slide artwork instead of a
    flat dark rectangle. This keeps the preview looking like an Elite slide.
    """
    left, top, right, bottom = box
    width = max(1, right - left)
    height = max(1, bottom - top)

    sample_left = max(0, left - 14)
    sample_right = max(sample_left + 2, left - 2)
    sample = image.crop(
        (sample_left, top, sample_right, bottom)
    ).convert("RGBA")

    sample = sample.resize(
        (width, height),
        Image.Resampling.BILINEAR,
    )
    sample = sample.filter(
        ImageFilter.GaussianBlur(2.5)
    )

    image.paste(sample, (left, top))


def _clean_elite_thumbnail_background(image):
    """
    Build a clean Elite-looking thumbnail background from the template art.

    The original QuizXpress category preview has last week's dark text card
    baked into the PNG. Rebuild that center from the untouched top artwork and
    feather it into the surrounding blue/purple design so the new preview has
    no artificial black card.
    """
    image = image.convert("RGBA")
    width, height = image.size

    left = max(0, int(width * 0.12))
    right = min(width, int(width * 0.89))
    top = max(0, int(height * 0.15))
    bottom = min(height, int(height * 0.85))

    patch_w = max(1, right - left)
    patch_h = max(1, bottom - top)

    source_bottom = max(4, int(height * 0.21))
    source = image.crop(
        (left, 1, right, source_bottom)
    )
    source = source.resize(
        (patch_w, patch_h),
        Image.Resampling.BILINEAR,
    )
    source = source.filter(
        ImageFilter.GaussianBlur(1.2)
    )

    mask = Image.new(
        "L",
        (patch_w, patch_h),
        0,
    )
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        (0, 0, patch_w - 1, patch_h - 1),
        radius=max(5, int(min(patch_w, patch_h) * 0.18)),
        fill=255,
    )
    mask = mask.filter(
        ImageFilter.GaussianBlur(4.5)
    )

    clean = image.copy()
    clean.paste(
        source,
        (left, top),
        mask,
    )

    return clean


def _draw_centered_text(
    draw,
    y,
    text,
    font,
    fill,
    width=160,
    stroke_width=1,
    stroke_fill=(0, 0, 0, 235),
):
    text = str(text or "")
    box = draw.textbbox(
        (0, 0),
        text,
        font=font,
        stroke_width=stroke_width,
    )
    text_width = box[2] - box[0]
    x = max(2, (width - text_width) // 2)
    draw.text(
        (x, y),
        text,
        fill=fill,
        font=font,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill,
    )


def _fit_font_for_lines(draw, text, max_width, max_lines, start_size, min_size=4, bold=True):
    """Choose the largest small thumbnail font that fits the requested lines."""
    for size in range(start_size, min_size - 1, -1):
        font = _font(size, bold=bold)
        lines = _wrap_pixels(
            draw,
            text,
            font,
            max_width,
            max_lines,
        )
        if not lines:
            return font, []

        # _wrap_pixels adds an ellipsis when it had to truncate. Prefer a
        # smaller font if possible before accepting a truncated thumbnail.
        if not lines[-1].endswith("…"):
            return font, lines

    font = _font(min_size, bold=bold)
    return font, _wrap_pixels(
        draw,
        text,
        font,
        max_width,
        max_lines,
    )


def _answer_box_text(draw, text, font, max_width):
    """Compact one answer for a 160x90 host thumbnail."""
    text = str(text or "").strip()
    if not text:
        return ""

    box = draw.textbbox((0, 0), text, font=font)
    if box[2] - box[0] <= max_width:
        return text

    shortened = text
    while shortened:
        candidate = shortened.rstrip() + "…"
        box = draw.textbbox((0, 0), candidate, font=font)
        if box[2] - box[0] <= max_width:
            return candidate
        shortened = shortened[:-1]

    return "…"


def _draw_mc_answer_grid(
    image,
    draw,
    answers,
    correct_index=-1,
):
    """
    Draw a host-readable 2-column answer grid. Four-choice questions use
    2x2; six-choice questions use 2x3. The correct answer gets a bright
    outline and check mark, similar to native QuizXpress previews.
    """
    answers = list(answers or [])
    count = len(answers)
    if count not in (4, 6):
        return

    cols = 2
    rows = 2 if count == 4 else 3

    left_margin = 5
    right_margin = 5
    gap_x = 4
    gap_y = 3
    grid_top = 42 if count == 4 else 39
    grid_bottom = 87

    total_w = image.width - left_margin - right_margin
    box_w = (total_w - gap_x) // 2
    available_h = grid_bottom - grid_top
    box_h = (available_h - gap_y * (rows - 1)) // rows

    letter_font = _font(7, bold=True)
    answer_font = _font(7 if count == 4 else 6, bold=True)
    letters = "ABCDEF"

    for i, answer in enumerate(answers):
        row = i // cols
        col = i % cols
        x1 = left_margin + col * (box_w + gap_x)
        y1 = grid_top + row * (box_h + gap_y)
        x2 = x1 + box_w
        y2 = y1 + box_h

        is_correct = i == correct_index

        fill = (8, 8, 18, 178)
        outline = (
            (80, 235, 118, 255)
            if is_correct
            else (210, 214, 230, 185)
        )
        width = 2 if is_correct else 1

        draw.rounded_rectangle(
            (x1, y1, x2, y2),
            radius=3,
            fill=fill,
            outline=outline,
            width=width,
        )

        letter = letters[i]
        draw.text(
            (x1 + 3, y1 + max(1, (box_h - 6) // 2)),
            letter,
            fill=(245, 248, 255, 255),
            font=letter_font,
            stroke_width=1,
            stroke_fill=(0, 0, 0, 245),
        )

        check_space = 9 if is_correct else 2
        text_x = x1 + 13
        max_text_width = max(10, x2 - text_x - check_space - 2)
        shown = _answer_box_text(
            draw,
            answer,
            answer_font,
            max_text_width,
        )
        text_box = draw.textbbox((0, 0), shown, font=answer_font)
        text_h = text_box[3] - text_box[1]
        text_y = y1 + max(1, (box_h - text_h) // 2 - 1)

        draw.text(
            (text_x, text_y),
            shown,
            fill=(255, 255, 255, 255),
            font=answer_font,
            stroke_width=1,
            stroke_fill=(0, 0, 0, 245),
        )

        if is_correct:
            # Draw the check mark ourselves instead of relying on a font glyph.
            # It stays visible even at QuizXpress's tiny 160x90 thumbnail size.
            mid_y = y1 + box_h // 2
            check_x = x2 - 9
            draw.line(
                (check_x - 3, mid_y, check_x - 1, mid_y + 3),
                fill=(82, 245, 119, 255),
                width=2,
            )
            draw.line(
                (check_x - 1, mid_y + 3, check_x + 4, mid_y - 3),
                fill=(82, 245, 119, 255),
                width=2,
            )


def _make_content_thumbnail(
    old_png,
    slot,
    category,
    question,
    correct,
    mode="question",
    clear_image=False,
    answers=None,
    correct_index=-1,
):
    """
    Host/editor thumbnail only.

    Checkpoint 6.8 keeps the existing artwork treatment but improves host readability with Tahoma/Verdana-first small-screen fonts and slightly larger category/question/answer text. The thumbnail remains a fixed 160x90 QuizXpress cache image; real game slides are untouched.
    Normal question previews show the current question plus all 4 or 6 displayed
    choices in a compact two-column grid, with the actual exported correct answer
    checked. This does not alter the real QuizXpress slide or its media objects.
    """
    original = Image.open(io.BytesIO(old_png)).convert("RGBA")

    # Checkpoint 6.6: revert the plain-background experiment and return to
    # the proven 6.4 thumbnail artwork treatment. This changes ONLY the
    # host/editor thumbnail cache; it never changes the real QX game slides.
    if mode in ("category", "question"):
        image = _clean_elite_thumbnail_background(original)
    else:
        image = original.copy()

    draw = ImageDraw.Draw(image, "RGBA")

    title_font = _font(10, bold=True)
    body_font = _font(9, bold=True)
    small_font = _font(8, bold=False)

    if mode == "category":
        match = re.match(r"R([1-4])Q([1-6])", slot or "")
        if match:
            round_num = int(match.group(1))
            question_num = int(match.group(2))
            points = round_num * 10
            top_line = f"Round {round_num} Question {question_num}"
            points_line = f"{points} Points"
        else:
            top_line = slot
            points_line = ""

        _draw_centered_text(
            draw,
            22,
            top_line,
            title_font,
            (255, 255, 255, 250),
            image.width,
        )

        cat_font, lines = _fit_font_for_lines(
            draw,
            category,
            132,
            2,
            10,
            min_size=7,
            bold=True,
        )
        line_h = 10 if getattr(cat_font, "size", 8) >= 8 else 8
        total_h = max(1, len(lines)) * line_h
        y = max(35, 49 - total_h // 2)
        for line in lines:
            _draw_centered_text(
                draw,
                y,
                line,
                cat_font,
                (255, 255, 255, 250),
                image.width,
            )
            y += line_h

        if points_line:
            _draw_centered_text(
                draw,
                68,
                points_line,
                title_font,
                (255, 255, 255, 250),
                image.width,
            )

    elif mode == "roulette":
        _soft_erase_thumbnail_region(
            image,
            (13, 15, 147, 76),
            blur_radius=5,
        )
        _draw_centered_text(
            draw,
            17,
            f"{slot} ROULETTE",
            title_font,
            (255, 255, 255, 245),
            image.width,
        )

        hint_font, lines = _fit_font_for_lines(
            draw,
            question,
            126,
            4,
            8,
            min_size=6,
            bold=True,
        )
        y = 34
        step = 10 if getattr(hint_font, "size", 7) >= 7 else 8
        for line in lines:
            _draw_centered_text(
                draw,
                y,
                line,
                hint_font,
                (255, 255, 255, 245),
                image.width,
            )
            y += step

    elif mode == "wager_reveal":
        _soft_erase_thumbnail_region(
            image,
            (10, 10, 150, 80),
            blur_radius=5,
        )
        _draw_centered_text(
            draw,
            12,
            f"{slot} WAGER",
            title_font,
            (255, 255, 255, 245),
            image.width,
        )

        qfont, lines = _fit_font_for_lines(
            draw,
            question,
            134,
            4,
            7,
            min_size=5,
            bold=True,
        )
        y = 27
        step = 9 if getattr(qfont, "size", 6) >= 6 else 7
        for line in lines:
            _draw_centered_text(
                draw,
                y,
                line,
                qfont,
                (255, 255, 255, 245),
                image.width,
            )
            y += step

        answer_font = _font(7, bold=True)
        answer_text = f"Answer: {correct}"
        shown = _answer_box_text(
            draw,
            answer_text,
            answer_font,
            134,
        )
        _draw_centered_text(
            draw,
            72,
            shown,
            answer_font,
            (110, 245, 135, 255),
            image.width,
        )

    else:
        # A compact centered header gives the host the current question at a
        # glance. Use the full thumbnail width because host readability is more
        # valuable here than recreating every media-layout detail at 160x90.
        slot_font = _font(7, bold=True)
        slot_label = f"{slot}  {category}".strip()
        shown_slot = _answer_box_text(
            draw,
            slot_label,
            slot_font,
            148,
        )
        _draw_centered_text(
            draw,
            3,
            shown_slot,
            slot_font,
            (206, 225, 255, 235),
            image.width,
        )

        qfont, qlines = _fit_font_for_lines(
            draw,
            question,
            148,
            3,
            9,
            min_size=6,
            bold=True,
        )
        step = 9 if getattr(qfont, "size", 7) >= 7 else 7
        total_h = max(1, len(qlines)) * step
        y = max(12, 27 - total_h // 2)
        for line in qlines:
            _draw_centered_text(
                draw,
                y,
                line,
                qfont,
                (255, 255, 255, 250),
                image.width,
            )
            y += step

        if answers:
            _draw_mc_answer_grid(
                image,
                draw,
                answers,
                correct_index,
            )
        elif correct:
            answer_font = _font(7, bold=True)
            shown = _answer_box_text(
                draw,
                f"✓ {correct}",
                answer_font,
                142,
            )
            _draw_centered_text(
                draw,
                70,
                shown,
                answer_font,
                (93, 245, 120, 255),
                image.width,
            )

    return image.convert("RGB")

def _patch_thumbnail_cache(qx_path, rowmap):
    thumbs = extract_stream(qx_path, "thumbnails")
    ranges = _thumbnail_png_ranges(thumbs)

    replacements = {}

    for slot, row in rowmap.items():
        if row.get("special"):
            placeholder = SPECIAL_SLOT_PLACEHOLDERS[slot]
            category = placeholder["category"]
            question = placeholder["question"]
            answers = list(placeholder["answers"])
            correct_index = 0
            correct = answers[0] if answers else "MANUAL UPDATE"
        else:
            category = (row.get("category") or "").strip()
            question = (row.get("question") or "").strip()
            correct = (row.get("correct") or "").strip()
            answers = list(row.get("_thumb_answers") or [])
            correct_index = int(row.get("_thumb_correct_index", -1))

        cat_index = CATEGORY_THUMBS.get(slot)
        if cat_index is not None:
            start, end = ranges[cat_index]
            old_png = thumbs[start:end]
            image = _make_content_thumbnail(
                old_png,
                slot,
                category,
                question,
                correct,
                mode="category",
            )
            replacements[cat_index] = _png_with_exact_size(
                image,
                end - start,
            )

        question_index = QUESTION_THUMBS.get(slot)
        if question_index is not None:
            start, end = ranges[question_index]

            # Use the matching category artwork as the clean Elite base. The
            # actual R3Q4/R4Q5 media objects remain preserved in the QX; only
            # their tiny host thumbnail is simplified for readability.
            if cat_index is not None:
                cat_start, cat_end = ranges[cat_index]
                old_png = thumbs[cat_start:cat_end]
            else:
                old_png = thumbs[start:end]

            image = _make_content_thumbnail(
                old_png,
                slot,
                category,
                question,
                correct,
                mode="question",
                clear_image=True,
                answers=answers,
                correct_index=correct_index,
            )
            replacements[question_index] = _png_with_exact_size(
                image,
                end - start,
            )

        if slot in ROULETTE_THUMBS:
            hint = (row.get("roulette_hint") or "").strip()
            if not hint:
                hint = "HINT TO ADD IN QX"
            idx = ROULETTE_THUMBS[slot]
            start, end = ranges[idx]
            old_png = thumbs[start:end]
            image = _make_content_thumbnail(
                old_png,
                slot,
                category,
                hint,
                correct,
                mode="roulette",
            )
            replacements[idx] = _png_with_exact_size(
                image,
                end - start,
            )

    wager = rowmap.get("R4Q6")
    if wager:
        idx = WAGER_REVEAL_THUMB
        start, end = ranges[idx]
        old_png = thumbs[start:end]
        image = _make_content_thumbnail(
            old_png,
            "R4Q6",
            (wager.get("category") or "").strip(),
            (wager.get("question") or "").strip(),
            (wager.get("correct") or "").strip(),
            mode="wager_reveal",
        )
        replacements[idx] = _png_with_exact_size(
            image,
            end - start,
        )

    if not replacements:
        return 0

    patched = bytearray(thumbs)

    for idx, new_png in replacements.items():
        start, end = ranges[idx]
        if len(new_png) != end - start:
            raise ValueError(
                f"Thumbnail {idx + 1} size changed unexpectedly."
            )
        patched[start:end] = new_png

    if len(patched) != len(thumbs):
        raise ValueError(
            "Thumbnail cache stream changed size unexpectedly."
        )

    replace_stream_same_size(
        qx_path,
        qx_path,
        "thumbnails",
        bytes(patched),
    )

    verify = extract_stream(qx_path, "thumbnails")
    if verify != bytes(patched):
        raise ValueError(
            "Generated QX failed thumbnail-cache verification."
        )

    return len(replacements)

def build_full_game(src, dst, rows):
    src = Path(src)
    dst = Path(dst)

    if not src.is_file():
        raise ValueError("Template QX was not found.")

    if src.resolve() == dst.resolve():
        raise ValueError("The source QX is protected and cannot be overwritten.")

    rowmap = {row.get("slot"): row for row in rows if row.get("slot")}
    expected_slots = {f"R{r}Q{q}" for r in range(1, 5) for q in range(1, 7)}
    missing = sorted(expected_slots - set(rowmap))
    if missing:
        raise ValueError("Missing game slots: " + ", ".join(missing))

    # Manual-media rows are optional and determined by the imported sheet.
    # Only the known Regular Elite media slots may be marked special.
    active_special_slots = {
        slot for slot, row in rowmap.items() if row.get("special")
    }
    invalid_special = sorted(active_special_slots - MANUAL_CAPABLE_SLOTS)
    if invalid_special:
        raise ValueError(
            "Unexpected special/manual slot(s): " + ", ".join(invalid_special)
        )

    # Roulette hints are optional. A blank Review field intentionally clears
    # last week's hint text so stale weekly content cannot carry forward.

    # Validate wager.
    wager = rowmap["R4Q6"]
    if not (wager.get("question") or "").strip():
        raise ValueError("R4Q6 Wager is missing its question.")
    if not (wager.get("correct") or "").strip():
        raise ValueError("R4Q6 Wager is missing its typed correct answer.")

    slides = extract_stream(src, "slides")
    recs = string_records(slides)
    by_start = {r["start"]: r for r in recs}

    def rec_at(start, label):
        rec = by_start.get(start)
        if rec is None:
            raise ValueError(
                f"The selected QX does not match the Checkpoint 6.8 FINAL MASTER UPDATED CONVERTER TEMPLATE structure "
                f"({label} was not found)."
            )
        return rec

    # Strong structural checks before touching anything.
    for slot, start in TITLE_STARTS.items():
        rec = rec_at(start, f"{slot} title")
        if not rec["text"].startswith(slot.replace("R", "Round ").replace("Q", " Question ")):
            # Handle exact formatting more simply with regex.
            m = re.match(r"Round\s+([1-4])\s+Question\s+([1-6])", rec["text"])
            expected = re.match(r"R([1-4])Q([1-6])", slot)
            if not m or not expected or m.groups() != expected.groups():
                raise ValueError(
                    "The selected QX is not the Checkpoint 6.8 FINAL MASTER UPDATED CONVERTER TEMPLATE structure. Export stopped."
                )

    # Build answer-letter patterns from the source game itself. Manual-media
    # rows are excluded dynamically, so the same engine supports a blank media
    # slot one week and a fully imported question in that slot another week.
    four_slots = [
        f"R{r}Q{q}"
        for r in (1, 2, 3)
        for q in range(1, 7)
        if f"R{r}Q{q}" not in active_special_slots
    ]
    six_slots = [
        f"R4Q{q}"
        for q in range(1, 6)
        if f"R4Q{q}" not in active_special_slots
    ]

    source_four = [chr(slides[KEY_OFFSETS[s]]) for s in four_slots]
    source_six = [chr(slides[KEY_OFFSETS[s]]) for s in six_slots]

    if any(c not in "ABCD" for c in source_four):
        raise ValueError("Could not verify the source four-choice answer key.")
    if any(c not in "ABCDEF" for c in source_six):
        raise ValueError("Could not verify the source six-choice answer key.")

    target_four = _generate_balanced_key(source_four, "ABCD")
    target_six = _generate_balanced_key(source_six, "ABCDEF")

    target_by_slot = {}
    for slot, letter in zip(four_slots, target_four):
        target_by_slot[slot] = letter
    for slot, letter in zip(six_slots, target_six):
        target_by_slot[slot] = letter

    replacements = []

    def add_text_record(rec, newtext, label):
        replacements.append(
            (rec["prefix"], rec["end"], payload(newtext), label)
        )

    # Main question slots.
    for r in range(1, 5):
        for q in range(1, 7):
            slot = f"R{r}Q{q}"
            row = rowmap[slot]

            if slot in active_special_slots:
                placeholder = SPECIAL_SLOT_PLACEHOLDERS[slot]
                category = placeholder["category"]
                question = placeholder["question"]
            else:
                category = (row.get("category") or "").strip()
                question = (row.get("question") or "").strip()

                if not category:
                    raise ValueError(f"{slot} is missing its Category.")
                if not question:
                    raise ValueError(f"{slot} is missing its Question.")

            # Category/title.
            title_rec = rec_at(TITLE_STARTS[slot], f"{slot} title")
            title_parts = title_rec["text"].split("\r\n")
            if len(title_parts) < 2:
                raise ValueError(f"Could not parse the {slot} title/category.")
            title_parts[1] = category
            add_text_record(
                title_rec,
                "\r\n".join(title_parts),
                f"{slot} category"
            )

            # Question text.
            question_rec = rec_at(QUESTION_STARTS[slot], f"{slot} question")
            add_text_record(question_rec, question, f"{slot} question")

            selected_mp3 = (row.get("mp3_path") or "").strip()
            if selected_mp3:
                audio_path_start = AUDIO_PATH_STARTS.get(slot)
                if audio_path_start is None:
                    raise ValueError(f"{slot}: no editable MP3 path is mapped yet.")
                audio_path_rec = rec_at(audio_path_start, f"{slot} MP3 path")
                add_text_record(
                    audio_path_rec,
                    selected_mp3,
                    f"{slot} MP3 path",
                )

            if slot in active_special_slots:
                # Remove last week's weekly facts while keeping the permanent
                # host instruction text, then replace stale answers with obvious
                # placeholders. Existing picture/movie/song objects and all
                # scoring/timing/layout settings remain untouched.
                note_rec = rec_at(NOTE_STARTS[slot], f"{slot} notes")
                add_text_record(
                    note_rec,
                    _host_only(note_rec["text"]),
                    f"{slot} host notes",
                )

                placeholder_answers = SPECIAL_SLOT_PLACEHOLDERS[slot]["answers"]
                for answer_start, placeholder_answer in zip(
                    ANSWER_STARTS[slot],
                    placeholder_answers,
                ):
                    answer_rec = rec_at(answer_start, f"{slot} answer")
                    add_text_record(
                        answer_rec,
                        placeholder_answer,
                        f"{slot} placeholder answer",
                    )

                # Use A as a harmless placeholder correct key. The host will
                # choose the real correct answer while manually completing the
                # media slot in QuizXpress.
                key_offset = KEY_OFFSETS[slot]
                replacements.append(
                    (
                        key_offset,
                        key_offset + 1,
                        b"A",
                        f"{slot} placeholder correct key",
                    )
                )

                row["_thumb_answers"] = list(placeholder_answers)
                row["_thumb_correct_index"] = 0
                row["_thumb_correct_letter"] = "A"
                continue

            if slot == "R4Q6":
                # Wager has one typed answer, not A-F choices.
                correct = (row.get("correct") or "").strip()

                host_note = rec_at(WAGER_HOST_NOTE_START, "R4Q6 host note")
                old_host_text = host_note["text"]

                new_host_text, count = re.subn(
                    r"ANSWER:\s*[^\r\n]*\s*",
                    f"ANSWER:   {correct} \r\n\r\n",
                    old_host_text,
                    count=1,
                )
                if count != 1:
                    raise ValueError("Could not locate the Wager answer field inside the host notes.")

                add_text_record(host_note, new_host_text, "R4Q6 host answer")

                reveal_rec = rec_at(WAGER_REVEAL_START, "R4Q6 answer reveal")
                add_text_record(
                    reveal_rec,
                    f"{question}\r\n\r\nAnswer: {correct}",
                    "R4Q6 answer reveal",
                )

                # R4Q6 factual notes are used as our safe internal padding record.
                # The user's new factual note is intentionally not placed here during
                # the stream-size balancing step; blank is fine for V1.
                continue

            # Normal weekly note: preserve permanent host instruction only.
            note_rec = rec_at(NOTE_STARTS[slot], f"{slot} notes")
            host = _host_only(note_rec["text"])
            weekly = (row.get("notes") or "").strip()
            new_note = host + (("\r\n\r\n" + weekly) if weekly else "")
            add_text_record(note_rec, new_note, f"{slot} notes")

            # Roulette hint. The new approved master intentionally stores blank
            # hint records, so use their mapped record positions directly.
            if slot in ROULETTE_HINT_STARTS:
                hint_rec = rec_at(
                    ROULETTE_HINT_STARTS[slot],
                    f"{slot} Roulette hint",
                )
                hint = (row.get("roulette_hint") or "").strip()
                add_text_record(hint_rec, hint, f"{slot} Roulette hint")

            # Multiple-choice answers.
            max_answers = 6 if slot.startswith("R4") else 4
            choices = [
                (x or "").strip()
                for x in row.get("answers", [])[:max_answers]
            ]

            if len(choices) != max_answers or any(not x for x in choices):
                raise ValueError(
                    f"{slot} must contain exactly {max_answers} populated answers before export."
                )

            correct_index = row.get("correct_index", -1)
            if (
                correct_index < 0
                or correct_index >= max_answers
                or not choices[correct_index]
            ):
                raise ValueError(f"{slot} has an invalid correct answer.")

            correct = choices[correct_index]
            distractors = [
                x for i, x in enumerate(choices)
                if i != correct_index
            ]

            alphabet = "ABCDEF" if max_answers == 6 else "ABCD"
            target_letter = target_by_slot[slot]
            target_index = alphabet.index(target_letter)

            display = []
            distractor_iter = iter(distractors)
            for i in range(max_answers):
                if i == target_index:
                    display.append(correct)
                else:
                    display.append(next(distractor_iter))

            answer_starts = ANSWER_STARTS[slot]
            for answer_start, new_answer in zip(answer_starts, display):
                answer_rec = rec_at(answer_start, f"{slot} answer")
                add_text_record(
                    answer_rec,
                    new_answer,
                    f"{slot} answer",
                )

            # Correct-answer key byte.
            key_offset = KEY_OFFSETS[slot]
            replacements.append(
                (
                    key_offset,
                    key_offset + 1,
                    target_letter.encode("ascii"),
                    f"{slot} correct key",
                )
            )

            # Keep the exact exported display order for the host thumbnail.
            # This makes its checked answer match the real QX answer key.
            row["_thumb_answers"] = list(display)
            row["_thumb_correct_index"] = target_index
            row["_thumb_correct_letter"] = target_letter

    # The final Wager factual-note string is blank in this test and also
    # acts as our invisible byte-balancing area.
    padding_record = rec_at(WAGER_FACT_NOTE_START, "R4Q6 factual note")
    replacements = _balance_replacements(replacements, padding_record)

    replacements.sort(key=lambda item: item[0])

    cursor = 0
    out = bytearray()
    for start, end, newbytes, label in replacements:
        if start < cursor:
            raise ValueError(f"Overlapping QX replacements near {label}.")
        out += slides[cursor:start]
        out += newbytes
        cursor = end
    out += slides[cursor:]

    if len(out) != len(slides):
        raise ValueError("Slides size mismatch after full-game export.")

    replace_stream_same_size(src, dst, "slides", bytes(out))

    # Re-open the generated slides stream as a final structural sanity check.
    check = extract_stream(dst, "slides")
    if len(check) != len(slides):
        raise ValueError("Generated QX failed final stream verification.")

    # The Checkpoint 6.8 FINAL MASTER UPDATED CONVERTER TEMPLATE already has old weekly
    # picture objects removed from normal question slides. Do NOT delete or
    # replace image streams here: permanent backgrounds/logos and the R3Q4/R4Q5
    # picture structures must remain exactly as designed.

    # Optional: only rows with an MP3 chosen in Review are changed.
    embedded_mp3s = embed_selected_mp3s(dst, rowmap)

    # Refresh host/editor thumbnail cache after media cleanup so it visually
    # matches the current weekly game rather than last week's template.
    thumbnail_count = _patch_thumbnail_cache(dst, rowmap)

    keys = {
        "Round 1": "".join(
            target_by_slot[s] for s in [f"R1Q{q}" for q in range(1, 7)]
            if s in target_by_slot
        ),
        "Round 2": "".join(
            target_by_slot[s] for s in [f"R2Q{q}" for q in range(1, 7)]
            if s in target_by_slot
        ),
        "Round 3": "".join(
            target_by_slot[s] for s in [f"R3Q{q}" for q in range(1, 7)]
            if s in target_by_slot
        ),
        "Round 4": "".join(
            target_by_slot[s] for s in [f"R4Q{q}" for q in range(1, 6)]
            if s in target_by_slot
        ),
    }

    return {
        "keys": keys,
        "manual_placeholder_slots": sorted(active_special_slots),
        "output": str(dst),
        "thumbnail_count": thumbnail_count,
        "embedded_mp3s": embedded_mp3s,
    }
