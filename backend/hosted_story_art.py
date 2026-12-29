"""Source-only contract for owner-approved story art linked to final audio cues.

No generation, storage provisioning, public mount or media fixtures. The optional
provider is intentionally absent in configured_app until a separate approved,
verified private archive publisher is implemented.
"""
import hashlib
import json
import math
import re

DEFAULT_SCENE_COUNT = 11  # Legacy timing-only draft helper, never the production semantic image count.
MAX_CUE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 16 * 1024 * 1024  # Untrusted-response safety bound, not a storage quota.


class ArtError(ValueError):
    """Invalid or unverified optional art; original theme remains usable."""


def _hex(value, length):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{%d}' % length, value) is not None


def _number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def parse_final_cues(blob):
    """Stable IDs are positional and belong to this *exact* finalized cue file.

    Current renderer has start/end seconds but no IDs. 1-based IDs preserve the
    existing array order without inventing any timestamp or re-reading text.
    """
    if not isinstance(blob, bytes) or not 0 < len(blob) <= MAX_CUE_BYTES:
        raise ArtError('Invalid final cue file')
    try:
        rows = json.loads(blob)
    except (ValueError, UnicodeError) as exc:
        raise ArtError('Invalid final cue JSON') from exc
    if not isinstance(rows, list) or not rows or len(rows) > 10000:
        raise ArtError('No usable final cues')
    cues = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ArtError('Invalid cue')
        start, end = row.get('start'), row.get('end')
        if not _number(start) or not _number(end) or not 0 <= start < end <= 3600:
            raise ArtError('Invalid cue interval')
        if cues and start < cues[-1]['end']:
            raise ArtError('Final cues overlap or are unordered')
        cues.append({'id': f'cue-{index:04d}', 'start': start, 'end': end})
    return cues


def propose_scene_ranges(cues, count=DEFAULT_SCENE_COUNT):
    """Draft contiguous cue groups, roughly balanced in audio time.

    This is a timing proposal, NOT a semantic scene plan or an approved image.
    A later planner may choose different real cue boundaries. We refuse a count
    greater than the number of final cues instead of inventing subdivisions.
    """
    if type(count) is not int or not 1 <= count <= len(cues):
        raise ArtError('Not enough final cues for the requested scene count')
    start, end = cues[0]['start'], cues[-1]['end']
    edges = [0]
    for index in range(1, count):
        target = start + (end - start) * index / count
        # Keep at least one real cue in every remaining scene.
        lo, hi = edges[-1] + 1, len(cues) - (count - index)
        edges.append(min(range(lo, hi + 1), key=lambda pos: abs(cues[pos]['start'] - target)))
    edges.append(len(cues))
    return [{'id':f'scene-{i+1:03d}', 'first_cue':cues[a]['id'], 'last_cue':cues[b-1]['id']}
            for i, (a,b) in enumerate(zip(edges, edges[1:]))]


def validate_manifest(manifest, chapter, version, cue_blob):
    """Validate complete approved artwork and derive exact scene intervals.

    Every cue is covered once, in order. Adjacent images change at the next
    scene's first actual cue start, bridging real narration pauses. The last
    image ends at the final actual cue end; outside cues the original theme is
    retained. Exact seconds come from the final immutable cue file, never a
    predicted duration or arbitrary timestamp in the art manifest.
    """
    fields={'schema','chapter','audio_version','art_revision','final_cues_sha256','approved','scenes'}
    if (not isinstance(manifest,dict) or set(manifest)!=fields or type(manifest['schema']) is not int
        or manifest['schema']!=1 or type(chapter) is not int or not 1<=chapter<=999999
        or type(manifest['chapter']) is not int or manifest['chapter']!=chapter
        or not _hex(version,32) or manifest['audio_version']!=version
        or not _hex(manifest['art_revision'],32) or manifest['approved'] is not True
        or not _hex(manifest['final_cues_sha256'],64)):
        raise ArtError('Unapproved or invalid art manifest')
    cues=parse_final_cues(cue_blob)
    if hashlib.sha256(cue_blob).hexdigest()!=manifest['final_cues_sha256']:
        raise ArtError('Art does not match this final audio timing')
    scenes=manifest['scenes']
    if not isinstance(scenes,list) or not 1<=len(scenes)<=len(cues):
        raise ArtError('Invalid scene count')
    positions={cue['id']:i for i,cue in enumerate(cues)}
    expected=0; verified=[]; image_digests=set()
    for index,scene in enumerate(scenes,1):
        if (not isinstance(scene,dict) or set(scene)!={'id','first_cue','last_cue','image'}
            or scene['id']!=f'scene-{index:03d}'
            or not isinstance(scene['first_cue'],str) or not isinstance(scene['last_cue'],str)):
            raise ArtError('Invalid scene identifier or cue range')
        lo,hi=positions.get(scene['first_cue']),positions.get(scene['last_cue'])
        if lo!=expected or hi is None or hi<expected:
            raise ArtError('Missing, repeated, out-of-order or invented cue ID')
        image=scene['image']
        if (not isinstance(image,dict) or set(image)!={'mime','sha256','bytes','width','height'}
            or image['mime']!='image/webp' or not _hex(image['sha256'],64)
            or type(image['bytes']) is not int or not 12<=image['bytes']<=MAX_IMAGE_BYTES
            or any(type(image[key]) is not int or not 1<=image[key]<=16384 for key in ('width','height'))):
            raise ArtError('Invalid approved image record')
        # Avoid silently publishing the same illustration ten times. A fixture can
        # use a unique synthetic hash per scene just as the real publisher must.
        if image['sha256'] in image_digests:
            raise ArtError('Duplicate story illustration')
        image_digests.add(image['sha256'])
        end=cues[hi+1]['start'] if hi+1<len(cues) else cues[hi]['end']
        verified.append({**scene,'start':cues[lo]['start'],'end':end})
        expected=hi+1
    if expected!=len(cues):
        raise ArtError('Incomplete scene coverage')
    return {**manifest,'scenes':verified}


def public_manifest(verified):
    ch,version,revision=verified['chapter'],verified['audio_version'],verified['art_revision']
    return {'chapter':ch,'audio_version':version,'art_revision':revision,'state':'ready',
            'scenes':[{'id':s['id'],'start':s['start'],'end':s['end'],
                       'url':f'/art/{ch}/{version}/{revision}/{s["id"]}.webp'} for s in verified['scenes']]}


def asset_bytes(provider,manifest,scene_id):
    """Check bytes against the approved manifest. Provider supplies private bytes.

    A publisher must perform actual WebP decode/dimension checks and visual QA
    before approval; the reader additionally checks the immutable bytes/digest.
    No filesystem path or raw storage object ID is accepted from the browser.
    """
    scene=next((r for r in manifest['scenes'] if r['id']==scene_id),None)
    if scene is None:
        raise ArtError('Unknown scene')
    image=scene['image']
    data=provider.read_asset(manifest['chapter'],manifest['audio_version'],manifest['art_revision'],scene_id)
    if (not isinstance(data,bytes) or len(data)!=image['bytes'] or data[:4]!=b'RIFF' or data[8:12]!=b'WEBP'
        or int.from_bytes(data[4:8],'little')!=len(data)-8
        or hashlib.sha256(data).hexdigest()!=image['sha256']):
        raise ArtError('Missing or changed approved illustration')
    return data
