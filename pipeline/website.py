"""5단계: 검수 결과로 웹사이트 파일(data/dist)과 서버용 검색 표(data/people.gen.js)를 만든다.
얼굴 특징과 명단은 사이트에 올라가지 않는다."""
import hashlib, secrets, shutil
from PIL import Image, ImageOps
from settings import *

Image.MAX_IMAGE_PIXELS = None
THUMB, PREVIEW = 480, 1800
PUBLIC = {"auto", "locked"}       # 자동 확정이거나 사람이 정한 사람만 검색된다
GEN = DATA / "people.gen.js"


def key_hash(salt, *parts):
    return hashlib.sha256("|".join([salt, *parts]).encode("utf-8")).hexdigest()


def render(p):
    """목록용 썸네일, 크게 보기용 미리보기, 원본(EXIF 촬영 일시 보존) 세 가지."""
    out = {k: DIST / "photos" / k / f"{p['id']}.jpg" for k in ("thumb", "preview", "original")}
    if not out["preview"].exists():
        for o in out.values():
            o.parent.mkdir(parents=True, exist_ok=True)
        im = ImageOps.exif_transpose(Image.open(p["path"])).convert("RGB")
        im.thumbnail((PREVIEW, PREVIEW), Image.LANCZOS)
        im.save(out["preview"], quality=82, optimize=True, progressive=True)
        im.thumbnail((THUMB, THUMB), Image.LANCZOS)
        im.save(out["thumb"], quality=72, optimize=True)
    if not out["original"].exists():
        shutil.copy2(p["path"], out["original"])
    return out["original"].stat().st_size


def people_table(photo_ids):
    """기수·이름·전화번호 뒷 4자리의 해시 → 사진 목록. 세 가지를 모두 맞혀야 열린다."""
    order = {pid: i for i, pid in enumerate(photo_ids)}
    found = {}
    for p in json.loads(CLUSTERS.read_text("utf-8"))["people"]:
        if p["label"] and p["status"] in PUBLIC:
            found.setdefault(p["label"], set()).update(f["photo"] for f in p["faces"] if f["photo"] in order)
    phones, salt = load_phones(), secrets.token_hex(16)
    table, names, missing = {}, {}, []
    for label, photos in found.items():
        cohort, _, name = label.partition("|")
        digits = phones.get((cohort, name))
        if not digits:
            missing.append(label)
            continue
        table[key_hash(salt, cohort, name, digits)] = {"cohort": cohort, "name": name, "photos": sorted(photos, key=order.get)}
        # 이름과 번호는 맞는데 기수만 틀렸을 때 맞는 기수를 알려주기 위한 표
        names.setdefault(key_hash(salt, name, digits), []).append(cohort)
    if missing:
        print("  전화번호가 없어 검색되지 않는 사람:", ", ".join(map(pretty, missing)))
    return salt, table, {k: sorted(v) for k, v in names.items()}


def run():
    con = db()
    rows = con.execute("SELECT * FROM photos ORDER BY COALESCE(taken,''), path").fetchall()
    photos = []
    for n, r in enumerate(rows, 1):
        photos.append([r["id"], r["w"], r["h"], render(r), r["taken"] or ""])
        if n % 50 == 0 or n == len(rows):
            print(f"  이미지 {n}/{len(rows)}", flush=True)
    write_data(photos)


def write_data(photos):
    shutil.copytree(WEB, DIST, dirs_exist_ok=True)
    (DIST / "data").mkdir(parents=True, exist_ok=True)
    (DIST / "data" / "photos.json").write_text(json.dumps(photos, separators=(",", ":")), "utf-8")
    (DIST / "data" / "site.json").write_text(json.dumps({"photoCount": len(photos), "totalBytes": sum(p[3] for p in photos)}), "utf-8")
    (DIST / ".assetsignore").write_text("photos/\n", "utf-8")     # 사진은 정적 파일이 아니라 R2로 나간다
    salt, table, names = people_table([p[0] for p in photos])
    GEN.write_text("// pipeline/website.py가 만든 파일. 사이트 파일로는 내려가지 않고 서버 코드 안에만 들어간다.\n"
                   f"export const SALT = {json.dumps(salt)};\n"
                   f"export const PEOPLE = {json.dumps(table, ensure_ascii=False, separators=(',', ':'))};\n"
                   f"export const NAMES = {json.dumps(names, ensure_ascii=False)};\n", "utf-8")
    print(f"완료: 사진 {len(photos)}장, 검색되는 사람 {len(table)}명 → {DIST}")
