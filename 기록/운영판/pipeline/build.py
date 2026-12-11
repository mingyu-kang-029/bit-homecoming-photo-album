"""5단계: 검수 결과로 웹사이트(dist/)를 만든다. 얼굴 벡터와 명단 전체는 사이트에 포함되지 않는다."""
import argparse, csv, hashlib, json, secrets, shutil
from PIL import Image, ImageOps
from common import *

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

Image.MAX_IMAGE_PIXELS = None
THUMB, PREVIEW = 480, 1800
PUBLIC = {"auto", "locked"}


PHONES = WORK / "phones.csv"            # 기수,이름,뒷4자리 (2026-12-07 삭제 대상)
GEN = PROJECT / "deploy" / "people.gen.js"


def key_hash(salt, *parts):
    return hashlib.sha256("|".join([salt, *parts]).encode("utf-8")).hexdigest()


def render(p, dist, force=False):
    """썸네일·미리보기·저장용 JPEG 생성. 원본이 JPEG면 그대로 복사해 화질·EXIF를 보존한다."""
    pid = p["id"]
    out = {k: dist / "photos" / k / f"{pid}.jpg" for k in ("thumb", "preview", "original")}
    for o in out.values():
        o.parent.mkdir(parents=True, exist_ok=True)
    if not all(out[k].exists() for k in ("thumb", "preview")) or force:
        im = ImageOps.exif_transpose(Image.open(p["work_path"])).convert("RGB")
        z = im.copy()
        z.thumbnail((PREVIEW, PREVIEW), Image.LANCZOS)
        z.save(out["preview"], quality=82, optimize=True, progressive=True)
        z.thumbnail((THUMB, THUMB), Image.LANCZOS)
        z.save(out["thumb"], quality=72, optimize=True)
    if not out["original"].exists() or force:
        if Path(p["path"]).suffix.lower() in (".jpg", ".jpeg"):
            shutil.copy2(p["path"], out["original"])
        else:
            im = ImageOps.exif_transpose(Image.open(p["work_path"])).convert("RGB")
            im.save(out["original"], quality=95, subsampling=0)
    return out["original"].stat().st_size


def run(asset_base=""):
    con = db()
    dec = load_decisions()
    data = json.loads(CLUSTERS.read_text("utf-8"))
    DIST.mkdir(parents=True, exist_ok=True)
    for name in ("data",):
        shutil.rmtree(DIST / name, ignore_errors=True)
    for f in WEB.rglob("*"):
        if f.is_file():
            t = DIST / f.relative_to(WEB)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)
    excluded = set(dec["excluded_photos"])
    rows = con.execute("SELECT * FROM photos WHERE analyzed=1 ORDER BY COALESCE(taken,''), path").fetchall()
    rows = [r for r in rows if r["id"] not in excluded]
    alive = {r["id"] for r in rows}
    photos = []
    for i, r in enumerate(rows, 1):
        size = render(r, DIST)
        photos.append([r["id"], r["w"], r["h"], size, r["taken"] or ""])
        if i % 50 == 0 or i == len(rows):
            print(f"  이미지 {i}/{len(rows)}", flush=True)

    # 내 사진 찾기 표는 사이트 파일이 아니라 서버 코드(deploy/people.gen.js)에만 넣는다.
    # 열쇠는 기수·이름·전화번호 뒷 4자리의 해시라, 세 가지를 모두 맞혀야 열린다.
    salt = secrets.token_hex(16)
    phones = {(r["기수"], r["이름"]): r["뒷4자리"] for r in csv.DictReader(open(PHONES, encoding="utf-8"))}
    people = {}
    held = []
    for p in data["people"]:
        if not p["label"] or p["status"] not in PUBLIC:
            held.append(p)
            continue
        e = people.setdefault(p["label"], set())
        e |= {f["photo"] for f in p["faces"] if f["photo"] in alive}
    for photo, labels in dec["photo_tags"].items():
        if photo in alive:
            for lab in labels:
                people.setdefault(lab, set()).add(photo)
    order = {r["id"]: i for i, r in enumerate(rows)}
    table, names, nophone = {}, {}, []
    for label, ph in people.items():
        cohort, _, name = label.partition("|")
        digits = phones.get((cohort, name))
        if not digits:
            nophone.append(label)
            continue
        table[key_hash(salt, cohort, name, digits)] = {"cohort": cohort, "name": name, "photos": sorted(ph, key=order.get)}
        names.setdefault(key_hash(salt, name, digits), []).append(cohort)
    GEN.write_text("// pipeline/build.py가 만든 파일. 직접 고치지 말 것. 사이트로는 내려가지 않는다.\n"
                   f"export const SALT = {json.dumps(salt)};\n"
                   f"export const PEOPLE = {json.dumps(table, ensure_ascii=False, separators=(',', ':'))};\n"
                   f"export const NAMES = {json.dumps({k: sorted(v) for k, v in names.items()}, ensure_ascii=False)};\n", "utf-8")
    if nophone:
        print("  전화번호가 없어 찾을 수 없는 사람:", ", ".join(nophone))
    (DIST / "data").mkdir(parents=True, exist_ok=True)
    (DIST / "data" / "photos.json").write_text(json.dumps(photos, separators=(",", ":")), "utf-8")
    (DIST / "data" / "site.json").write_text(json.dumps(
        {"assetBase": asset_base, "photoCount": len(photos), "peopleCount": len(people),
         "totalBytes": sum(p[3] for p in photos)}), "utf-8")
    print(f"완료: 사진 {len(photos)}장, 공개되는 사람 {len(people)}명, 검수 대기 {len(held)}명 → {DIST}")
