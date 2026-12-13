"""Conservative, approximate grouping for the Unknown faces gallery."""

from collections import defaultdict
from itertools import chain

import numpy as np


EXAMPLES_PER_GROUP = 10
MIN_PHOTOS_PER_GROUP = 11
GROUP_VERSION = b"unknown-face-groups-v1"
MIN_SIMILARITY = 0.56


def group_faces(vectors, photos):
    """Match to a high-quality representative, without chaining weak matches."""
    count = len(photos)
    if not count:
        return np.empty(0, dtype="<i4")
    tables = 8
    bits = 12
    rng = np.random.default_rng(2026)
    planes = rng.standard_normal((vectors.shape[1], tables * bits), dtype=np.float32)
    codes = np.empty((count, tables), dtype=np.uint16)
    weights = (1 << np.arange(bits, dtype=np.uint16))
    for start in range(0, count, 4096):
        chunk = vectors[start:start + 4096]
        signs = (chunk @ planes > 0).reshape(-1, tables, bits)
        codes[start:start + len(chunk)] = signs @ weights
    buckets = [defaultdict(list) for _ in range(tables)]
    group_ids = np.empty(count, dtype="<i4")
    photo_members = {}
    probes = (0, *(1 << bit for bit in range(bits)))
    for i, (photo, row) in enumerate(zip(photos, codes.tolist())):
        candidates = set(chain.from_iterable(
            bucket.get(code ^ mask, ())
            for bucket, code in zip(buckets, row)
            for mask in probes
        ))
        candidates = sorted(j for j in candidates if photo not in photo_members[j])
        if candidates:
            scores = (vectors[candidates] * vectors[i]).sum(axis=1)
            best = int(scores.argmax())
            if scores[best] >= MIN_SIMILARITY:
                rep = candidates[best]
                group_ids[i] = group_ids[rep]
                photo_members[rep].add(photo)
                continue
        group_ids[i] = i + 1
        photo_members[i] = {photo}
        for bucket, code in zip(buckets, row):
            bucket[code].append(i)
    return group_ids


def recurring_groups(items, boxes):
    """Count separate photos with unnamed faces, before applying view filters."""
    photos_by_group = defaultdict(set)
    for item in items:
        for face in boxes.get((item.path, item.size, item.mtime), ()):
            photos_by_group[face[5]].add(item.path)
    return {group for group, photos in photos_by_group.items() if len(photos) >= MIN_PHOTOS_PER_GROUP}


def sample_faces(items, boxes, eligible):
    """Keep eligible groups adjacent and limit the examples within the filters."""
    groups = {}
    for item in items:
        for face in boxes.get((item.path, item.size, item.mtime), ()):
            group = face[5]
            if group not in eligible:
                continue
            examples = groups.setdefault(group, [])
            if len(examples) < EXAMPLES_PER_GROUP:
                examples.append((item, face))
    return list(chain.from_iterable(groups.values())), len(groups)
