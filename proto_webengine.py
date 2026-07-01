# -*- coding: utf-8 -*-
"""
Прототип PonyXL Studio (раскладка B) на QWebEngineView — вид 1:1 с макетом.

Шаг 2: мост собирает РЕАЛЬНЫЙ промпт по тегам из базы (логика как в app.update_prompt):
  - выбор персонажа/одежды/позы/локации + активные моды -> теги;
  - префикс качества, определение секс-позы, подстановка цвета в одежду, авто 1girl/1boy, негатив;
  - данные читаются из database_sorted.txt (рядом с файлом или в текущей папке);
  - если база не найдена, показывается встроенный образец.

Чекпоинт читается из QSettings("PonyStudio","v6.5") + checkpoints.json (init_prompt -> префикс качества).

Запуск:
    pip install PyQt6 PyQt6-WebEngine
    python proto_webengine.py
(proto.html должен лежать рядом; для реальных данных рядом нужен database_sorted.txt)
"""
import os
import re
import sys
import json
import time
import random
import subprocess
import urllib.request
import urllib.parse
import sqlite3
import base64
import io

from PyQt6.QtCore import QObject, QUrl, QSettings, pyqtSlot
from PyQt6.QtWidgets import QApplication, QMainWindow
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebChannel import QWebChannel

# Цвета одежды — как в app.py (combo_color)
COLORS = [
    "None", "Red", "Blue", "Green", "White", "Black",
    "Pink", "Purple", "Yellow", "Orange", "Cyan", "Grey",
    "Brown", "Silver", "Gold",
]
SIZES = [[832, 1216], [1216, 832], [1024, 1024], [896, 1152], [1152, 896], [768, 1344], [1344, 768]]

# Ключевые слова «левых» (базовых) категорий — как в core.parse_database
LEFT_KEYWORDS = [
    "character", "персонаж", "outfit", "одежд",
    "pose", "поз", "location", "локац", "locations",
]
# Категории-моды, которые app.py не показывает плитками
SKIP_MOD = ["quality", "стил", "качеств"]

# Префикс качества и негатив — как в core/app.py
DEFAULT_QUALITY_PREFIX = "score_9, score_8_up, score_7_up, rating_explicit"
DEFAULT_NEG = (
    "score_6, score_5, score_4, source_pony, source_furry, "
    "(flat color:1.2), (monochrome:1.1), (censor:1.2), mosaic censoring, bar code, "
    "simple background, low quality, worst quality, sketch, "
    "embedding:easynegative, embedding:negative_hand-neg, "
    "6 toes, 6 fingers, (silhouette:1.4), black skin, dark skin, african, 2 penis, "
    "extra fingers, missing fingers, mutated hands, poorly drawn hands, "
    "malformed hands, fused fingers, too many fingers, claw, dirty hands, "
    "text, sub, Subtitles, line of moving, wood wall, 2 girls"
)
SEX_KEYWORDS = [
    "sex", "fucking", "blowjob", "handjob", "paizuri",
    "cowgirl", "cunnilingus", "penetration",
]

# Распарсенная БД с тегами (заполняется в build_state)
_BASE = {}   # {cat: {item_name: tags}}
_MODS = {}   # {cat: {item_name: tags}}
_SEL_COLOR = "None"          # текущий цвет одежды (set_color)
_GEN_W, _GEN_H = 832, 1216   # текущий размер (set_size)
_SEL_CKPT = ""               # выбранный чекпоинт (selected_checkpoint в QSettings)
_CKPT_CFG = {}               # checkpoints.json: {name: {"init_prompt": "..."}}
CKPT_EXTS = (".safetensors", ".ckpt", ".sft", ".pth")
_GEN_CFG = 2.5               # текущий CFG
_GEN_STEPS = 30              # текущий Steps
_SEL_THEME = "Neon Purple"   # текущая тема (по умолчанию как в прототипе)

# 10 тем из themes.py
THEMES = {
    "Obsidian Dark":  {"bg":"#1e1e1e","surface":"#252526","surface2":"#2d2d30","text":"#d4d4d4","primary":"#3b82f6","primary2":"#2563eb","accent":"#8b5cf6","secondary_text":"#a3a3a3","border":"#3c3c3c"},
    "Obsidian Light": {"bg":"#fcfcfc","surface":"#f4f4f5","surface2":"#e5e5e5","text":"#2e3338","primary":"#3b82f6","primary2":"#2563eb","accent":"#8b5cf6","secondary_text":"#5c6370","border":"#d4d4d8"},
    "Nord":           {"bg":"#2e3440","surface":"#3b4252","surface2":"#434c5e","text":"#eceff4","primary":"#88c0d0","primary2":"#81a1c1","accent":"#b48ead","secondary_text":"#d8dee9","border":"#4c566a"},
    "Dracula":        {"bg":"#282a36","surface":"#343746","surface2":"#44475a","text":"#f8f8f2","primary":"#bd93f9","primary2":"#9580d4","accent":"#ff79c6","secondary_text":"#8be9fd","border":"#565a73"},
    "Neon Purple":    {"bg":"#15131f","surface":"#1e1b2e","surface2":"#2a2640","text":"#e8e3ff","primary":"#a855f7","primary2":"#7c3aed","accent":"#ec4899","secondary_text":"#b9aee0","border":"#3a3458"},
    "Synthwave":      {"bg":"#1a1124","surface":"#251733","surface2":"#34204a","text":"#ffe3f6","primary":"#ff5fb3","primary2":"#c026d3","accent":"#22d3ee","secondary_text":"#f0a6d8","border":"#4a2a5e"},
    "Cyberpunk":      {"bg":"#0d0f12","surface":"#15191f","surface2":"#1f262e","text":"#d7fff5","primary":"#06b6d4","primary2":"#0891b2","accent":"#facc15","secondary_text":"#7fb6c0","border":"#243038"},
    "Emerald":        {"bg":"#0e1512","surface":"#15201b","surface2":"#1d2c25","text":"#d8f3e6","primary":"#10b981","primary2":"#059669","accent":"#34d399","secondary_text":"#93c4ad","border":"#25382f"},
    "Deep Ocean":     {"bg":"#0b1622","surface":"#122031","surface2":"#1b2f45","text":"#d6e6f5","primary":"#3b82f6","primary2":"#2563eb","accent":"#06b6d4","secondary_text":"#8fb0cf","border":"#243b54"},
    "Rose Dawn":      {"bg":"#fff7f5","surface":"#fdeeea","surface2":"#f7ddd6","text":"#4a3b3b","primary":"#ec4899","primary2":"#db2777","accent":"#f59e0b","secondary_text":"#9b7d7d","border":"#f0cfc6"},
}


def _base_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _settings():
    # то же хранилище, что и приложение: QSettings("PonyStudio", "v6.5")
    return QSettings("PonyStudio", "v6.5")


def _load_ckpt_cfg():
    """checkpoints.json рядом со скриптом: {name: {"init_prompt": "..."}}."""
    path = os.path.join(_base_dir(), "checkpoints.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print("[proto] ошибка чтения checkpoints.json:", e)
    return {}


def list_checkpoints_in_folder(folder):
    out = []
    try:
        if folder and os.path.isdir(folder):
            for fn in sorted(os.listdir(folder)):
                if fn.lower().endswith(CKPT_EXTS):
                    out.append(fn)
    except Exception as e:
        print("[proto] ошибка сканирования папки чекпоинтов:", e)
    return out


def get_checkpoint_list():
    """Список чекпоинтов: из ckpt_folder (если задана) либо ключи checkpoints.json."""
    folder = str(_settings().value("ckpt_folder", "") or "").strip()
    items = list_checkpoints_in_folder(folder)
    if not items:
        items = list(_CKPT_CFG.keys())
    if _SEL_CKPT and _SEL_CKPT not in items:
        items = [_SEL_CKPT] + items
    return items


def _init_checkpoints():
    """Читает selected_checkpoint из QSettings и конфиг checkpoints.json."""
    global _SEL_CKPT, _CKPT_CFG
    _CKPT_CFG = _load_ckpt_cfg()
    try:
        _SEL_CKPT = str(_settings().value("selected_checkpoint", "") or "")
    except Exception:
        _SEL_CKPT = ""


def _quality_prefix(name):
    """init_prompt выбранного чекпоинта либо дефолт — как app._quality_prefix."""
    cfg = _CKPT_CFG.get(name, {}) if name else {}
    p = (cfg.get("init_prompt", "") or "").strip()
    return p or DEFAULT_QUALITY_PREFIX


def _load_compat():
    """Карта совместимости «поза ↔ мод» из pose_mod_compat.json рядом со скриптом."""
    path = os.path.join(_base_dir(), "pose_mod_compat.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {
                        "universal_mods": data.get("universal_mods") or [],
                        "mod_poses": data.get("mod_poses") or {},
                    }
        except Exception as e:
            print("[proto] ошибка чтения pose_mod_compat.json:", e)
    return {"universal_mods": [], "mod_poses": {}}


def _qs_json(key, default):
    """Читает JSON-значение из QSettings по ключу."""
    try:
        raw = _settings().value(key, "")
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return default


_DEFAULT_COMFY_PATH = r"C:\POREVO\ComfyUI_windows_portable_nvidia\ComfyUI_windows_portable\run_nvidia_gpu.bat"
_comfy_proc = None
_pending_gens = {}


def _sanitize(s):
    """Убирает запрещённые в именах файлов символы — как app.get_save_path."""
    return re.sub(r'[<>:"/\\|?*]', "_", str(s or "")).strip()


def _build_save_path(selection):
    """Строит save_dir/персонаж/категория_позы/поза — логика app.get_save_path."""
    char, pose_cat, pose_name = "Unknown", "Unknown", "Unknown"
    for cat, text in (selection or {}).items():
        if not text or cat in ("__color__", "__ckpt__"):
            continue
        cl = str(cat).lower()
        if "char" in cl or "персонаж" in cl:
            char = _sanitize(text)
        elif "pose" in cl or "поз" in cl:
            pose_cat = _sanitize(cat)
            pose_name = _sanitize(text)
    default_root = os.path.join(_base_dir(), "output")
    root_dir = str(_settings().value("save_dir", default_root)) or default_root
    save_dir = os.path.join(root_dir, char, pose_cat, pose_name)
    os.makedirs(save_dir, exist_ok=True)
    return save_dir


_DEFAULT_COMFY_SERVER = "http://127.0.0.1:8188"


def _comfy_server():
    return str(_settings().value("comfy_server", _DEFAULT_COMFY_SERVER) or _DEFAULT_COMFY_SERVER).rstrip("/")


def _find_checkpoint_node(wf):
    """Узел чекпоинт-лоадера в workflow (как core.find_checkpoint_node)."""
    for nid, n in wf.items():
        ct = n.get("class_type", "")
        if ct in ("CheckpointLoaderSimple", "CheckpointLoader"):
            inp = n.get("inputs", {}) or {}
            for k in ("ckpt_name", "checkpoint", "base_ckpt_name", "model_name", "unet_name"):
                if k in inp:
                    return nid, k
    return "", ""


def _build_workflow(prompt, neg, w, h, checkpoint, seed=None, steps=None, cfg=None):
    """Готовит workflow_api.json под задание — логика ComfyAPI.send."""
    path = os.path.join(_base_dir(), "workflow_api.json")
    with open(path, "r", encoding="utf-8") as f:
        wf = json.load(f)
    nd_prompt, nd_neg, nd_sampler, nd_res = "77", "38", "31", "35"
    if nd_prompt in wf and "inputs" in wf[nd_prompt]:
        wf[nd_prompt]["inputs"]["text"] = prompt
    if nd_neg in wf and "inputs" in wf[nd_neg]:
        wf[nd_neg]["inputs"]["text"] = neg
    if nd_sampler in wf and "inputs" in wf[nd_sampler]:
        s = wf[nd_sampler]["inputs"]
        sd = int(seed) if seed is not None else random.randint(1, 10**15)
        # KSampler -> seed, KSamplerAdvanced -> noise_seed
        if "noise_seed" in s:
            s["noise_seed"] = sd
        if "seed" in s:
            s["seed"] = sd
        if steps is not None and "steps" in s:
            s["steps"] = int(steps)
        if cfg is not None and "cfg" in s:
            s["cfg"] = float(cfg)
    if nd_res in wf and "inputs" in wf[nd_res]:
        wf[nd_res]["inputs"]["width"] = int(w)
        wf[nd_res]["inputs"]["height"] = int(h)
    if checkpoint:
        cn, ck = _find_checkpoint_node(wf)
        if cn and ck:
            wf[cn]["inputs"][ck] = checkpoint
    return wf


_DEFAULT_THUMB_BOX = 220


def _history_db_path():
    default = os.path.join(_base_dir(), "history.sqlite")
    return str(_settings().value("history_db_path", default) or default)


def _ensure_history_db():
    """Создаёт таблицу generations, если БД/таблица отсутствуют (схема как в database_manager.py)."""
    try:
        path = _history_db_path()
        conn = sqlite3.connect(path)
        c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS generations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filepath TEXT,
            prompt TEXT,
            negative_prompt TEXT,
            ui_state TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )""")
        new_cols = {
            "character": "TEXT DEFAULT ''", "outfit": "TEXT DEFAULT ''",
            "pose": "TEXT DEFAULT ''", "location": "TEXT DEFAULT ''",
            "style": "TEXT DEFAULT ''", "is_favorite": "BOOLEAN DEFAULT 0",
            "rating": "INTEGER DEFAULT 0",
        }
        existing = {row[1] for row in c.execute("PRAGMA table_info(generations)").fetchall()}
        for col, typ in new_cols.items():
            if col not in existing:
                c.execute(f"ALTER TABLE generations ADD COLUMN {col} {typ}")
        for idx in ("character", "pose", "outfit", "timestamp", "is_favorite"):
            c.execute(f"CREATE INDEX IF NOT EXISTS idx_gen_{idx} ON generations({idx})")
        conn.commit()
        conn.close()
    except Exception as e:
        print("[proto] ошибка _ensure_history_db:", e)


def _gen_meta_from_selection(sel):
    """Извлекает character/pose/outfit/location/style из выбора."""
    char = pose = outfit = location = style = ""
    for cat, val in (sel or {}).items():
        if not val or cat in ("__color__", "__ckpt__"):
            continue
        lc = str(cat).lower()
        if "char" in lc or "персонаж" in lc:
            char = val
        elif "pose" in lc or "поз" in lc:
            pose = val
        elif "outfit" in lc or "костюм" in lc or "одежд" in lc:
            outfit = val
        elif "location" in lc or "локац" in lc:
            location = val
        elif "style" in lc or "стил" in lc:
            style = val
    return char, pose, outfit, location, style


def _thumb_data_uri(filepath, box=_DEFAULT_THUMB_BOX):
    """data: URI миниатюры. Сначала ищет в thumbs/, потом пережимает через PIL."""
    if filepath:
        # 1) Проверяем готовый thumb в thumbs/
        try:
            thumb_dir = os.path.join(os.path.dirname(_history_db_path()), "thumbs")
            thumb_path = os.path.join(thumb_dir, os.path.splitext(os.path.basename(filepath))[0] + "_thumb.jpg")
            if os.path.exists(thumb_path):
                with open(thumb_path, "rb") as f:
                    data = f.read()
                return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        except Exception:
            pass
    # 2) Fallback — пережимаем через PIL
    try:
        from PIL import Image
        img = Image.open(filepath)
        img.thumbnail((box, box))
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def _record_generation(filepath, ctx):
    """INSERT новой генерации в history.sqlite (порт HistoryDB.add_generation)."""
    try:
        sel = ctx.get("selection", {}) or {}
        combos = {k: v for k, v in sel.items() if k not in ("__color__", "__ckpt__")}
        char, pose, outfit, location, style = _gen_meta_from_selection(sel)
        ui_state = {"combos": combos, "switches": ctx.get("mods", []) or []}
        conn = sqlite3.connect(_history_db_path())
        conn.execute(
            "INSERT INTO generations (filepath, prompt, negative_prompt, ui_state, character, outfit, pose, location, style, seed, width, height, generation_source) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                filepath, ctx.get("prompt", ""), ctx.get("neg", ""),
                json.dumps(ui_state, ensure_ascii=False),
                char, outfit, pose, location, style,
                ctx.get("seed"), int(ctx.get("w") or 0), int(ctx.get("h") or 0), "proto",
            ),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        print("[proto] ошибка _record_generation:", e)


def _build_randomizer():
    """Конфиг рандомайзера из QSettings (режим/шансы/исключения/статистика) — как Randomizer."""
    excluded = _qs_json("random_excluded_mods", [])
    return {
        "mode": str(_settings().value("random_mode", "chaos") or "chaos"),
        "mod_chances": _qs_json("random_mod_chances", {}),
        "excluded": excluded if isinstance(excluded, list) else [],
        "fav_list": _qs_json("fav_list", []),
        "default_chance": 0.35,
        "stats": {
            "global": _qs_json("random_global_stats", {}),
            "manual": _qs_json("random_manual_stats", {}),
            "mod_pose": _qs_json("random_modpose_stats", {}),
            "rating": _qs_json("random_rating_stats", {}),
        },
    }


def _find_db():
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (here, os.getcwd()):
        p = os.path.join(d, "database_sorted.txt")
        if os.path.exists(p):
            return p
    return None


def parse_database(filename):
    """Мини-парсер database_sorted.txt (логика как в core.parse_database)."""
    base, mods = {}, {}
    cur_cat = None
    cur_name = None
    try:
        with open(filename, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("###"):
                    cur_cat = line.replace("###", "").strip()
                    is_left = any(kw in cur_cat.lower() for kw in LEFT_KEYWORDS)
                    target = base if is_left else mods
                    target.setdefault(cur_cat, {})
                elif line.startswith(">"):
                    cur_name = line.split(":", 1)[1].strip() if ":" in line else line.strip("> ")
                elif line.startswith("Tags:"):
                    if cur_cat and cur_name:
                        is_left = any(kw in cur_cat.lower() for kw in LEFT_KEYWORDS)
                        target = base if is_left else mods
                        target.setdefault(cur_cat, {})
                        target[cur_cat][cur_name] = line.replace("Tags:", "").strip()
    except Exception as e:
        print("[proto] ошибка парсинга базы:", e)
    return base, mods


def _fallback_state():
    return {
        "source": "fallback",
        "colors": COLORS,
        "sizes": SIZES,
        "base": [
            {"name": "Character", "items": ["1girl solo", "2girls", "1boy"]},
            {"name": "Outfit", "items": ["dress", "school uniform", "bikini"]},
            {"name": "Pose", "items": ["standing", "sitting", "lying"]},
            {"name": "Location", "items": ["bedroom", "beach", "forest"]},
        ],
        "mods": [
            {"name": "Lighting", "items": ["soft lighting", "rim light", "backlight", "neon"]},
            {"name": "Camera", "items": ["depth of field", "cinematic", "close-up"]},
            {"name": "Details", "items": ["detailed skin", "film grain", "glossy"]},
        ],
    }


def _set_db_from_parsed(base, mods):
    global _BASE, _MODS
    _BASE, _MODS = base, mods


def _set_db_from_fallback(state):
    """В fallback теги = имена (чтобы промпт всё равно собирался)."""
    global _BASE, _MODS
    _BASE, _MODS = {}, {}
    for c in state["base"]:
        _BASE[c["name"]] = {it: it for it in c["items"]}
    for c in state["mods"]:
        _MODS[c["name"]] = {it: it for it in c["items"]}


def build_state():
    _init_checkpoints()
    path = _find_db()
    if not path:
        print("[proto] database_sorted.txt не найден — показываю встроенный образец")
        st = _fallback_state()
        _set_db_from_fallback(st)
        st["checkpoints"] = get_checkpoint_list()
        st["checkpoint"] = _SEL_CKPT
        st["compat"] = _load_compat()
        st["randomizer"] = _build_randomizer()
        return st
    base, mods = parse_database(path)
    if not base and not mods:
        st = _fallback_state()
        _set_db_from_fallback(st)
        st["checkpoints"] = get_checkpoint_list()
        st["checkpoint"] = _SEL_CKPT
        st["compat"] = _load_compat()
        st["randomizer"] = _build_randomizer()
        return st
    _set_db_from_parsed(base, mods)

    def to_list(d, do_skip):
        out = []
        for cat, items in d.items():
            if do_skip and any(s in cat.lower() for s in SKIP_MOD):
                continue
            out.append({"name": cat, "items": list(items.keys())})
        return out

    print("[proto] загружена база:", os.path.basename(path),
          "| базовых категорий:", len(base), "| категорий модов:", len(mods))
    return {
        "source": os.path.basename(path),
        "colors": COLORS,
        "sizes": SIZES,
        "base": to_list(base, False),
        "mods": to_list(mods, True),
        "checkpoints": get_checkpoint_list(),
        "checkpoint": _SEL_CKPT,
        "compat": _load_compat(),
        "randomizer": _build_randomizer(),
    }


def _apply_color(tags, color):
    """Подстановка цвета в теги одежды — как app._apply_color."""
    if not color or color == "None":
        return tags
    c = color.lower()
    tags = re.sub(r"(<lora:[^>]+):1(?:\.0)?([>])", r"\1:0.7\2", tags)
    keywords = ["dress", "bikini", "skirt", "shirt", "suit", "armor", "latex", "fabric"]
    specific = ""
    for k in keywords:
        if k in tags.lower():
            specific = f"({c} {k}:1.4), "
            break
    return f"{specific}({c} fabric:1.2), {tags}, (colored {c}:1.2)"


def compose_prompt(selection, color, active_mods):
    """Собрать позитив/негатив — логика app.update_prompt."""
    parts = [_quality_prefix(_SEL_CKPT)]
    is_sex_pose = False
    has_boy = False

    for cat, items in _BASE.items():
        t = selection.get(cat)
        if not t or t not in items:
            continue
        tags = items[t]
        cl = cat.lower()
        if re.search(r"\b(1 boy|boy|male)\b", tags.lower()):
            has_boy = True
        if "pose" in cl or "поз" in cl:
            if "gesture" in t.lower() and "solo" not in tags.lower():
                tags = "solo, " + tags
            if "solo" not in cl and any(x in (t + tags).lower() for x in SEX_KEYWORDS):
                is_sex_pose = True
        if "outfit" in cl or "одежд" in cl:
            tags = _apply_color(tags, color)
        parts.append(tags)

    # активные моды -> теги (из показываемых категорий)
    modtags = {}
    for cat, items in _MODS.items():
        if any(s in cat.lower() for s in SKIP_MOD):
            continue
        for nm, tg in items.items():
            modtags[nm] = tg
    for m in active_mods:
        tg = modtags.get(m, m)
        parts.append(tg)
        if re.search(r"\b(1boy|1 boy|boy|male)\b", tg.lower()):
            has_boy = True

    if is_sex_pose:
        parts.insert(1, "1girl, 1boy, (huge penis:1.2)")
        has_boy = True
    elif has_boy:
        parts.insert(1, "1boy")
    else:
        parts.insert(1, "1girl")

    positive = ", ".join(p for p in parts if p)
    negative = DEFAULT_NEG if has_boy else ("1boy, 1 boy, " + DEFAULT_NEG)
    return {"prompt": positive, "negative": negative}


class Bridge(QObject):
    """Мост JS <-> Python."""

    @pyqtSlot(str)
    def log(self, msg):
        print("[UI ->]", msg)

    @pyqtSlot(result=str)
    def get_state(self):
        try:
            return json.dumps(build_state(), ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_state:", e)
            st = _fallback_state()
            _set_db_from_fallback(st)
            return json.dumps(st, ensure_ascii=False)

    @pyqtSlot(str, result=str)
    def compose(self, payload):
        """payload: {selection:{cat:item}, color:'Purple', mods:[...]} -> {prompt, negative}."""
        try:
            data = json.loads(payload or "{}")
            sel = data.get("selection", {}) or {}
            color = data.get("color") or _SEL_COLOR or "None"
            mods = data.get("mods", []) or []
            return json.dumps(compose_prompt(sel, color, mods), ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка compose:", e)
            return json.dumps({"prompt": "", "negative": DEFAULT_NEG}, ensure_ascii=False)

    @pyqtSlot(int, int)
    def set_size(self, w, h):
        global _GEN_W, _GEN_H
        _GEN_W, _GEN_H = int(w), int(h)
        print(f"[proto] размер -> {_GEN_W} x {_GEN_H}")

    @pyqtSlot(str)
    def set_color(self, name):
        global _SEL_COLOR
        _SEL_COLOR = name or "None"
        print(f"[proto] цвет одежды -> {_SEL_COLOR}")

    @pyqtSlot(result=str)
    def get_checkpoints(self):
        try:
            _init_checkpoints()
            return json.dumps({"list": get_checkpoint_list(), "selected": _SEL_CKPT}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_checkpoints:", e)
            return json.dumps({"list": [], "selected": ""}, ensure_ascii=False)

    @pyqtSlot(str)
    def set_checkpoint(self, name):
        global _SEL_CKPT
        _SEL_CKPT = name or ""
        try:
            _settings().setValue("selected_checkpoint", _SEL_CKPT)
        except Exception as e:
            print("[proto] ошибка set_checkpoint:", e)
        print(f"[proto] чекпоинт -> {_SEL_CKPT or '(нет)'} | префикс: {_quality_prefix(_SEL_CKPT)[:40]}...")

    @pyqtSlot(str)
    def set_random_mode(self, mode):
        try:
            _settings().setValue("random_mode", mode or "chaos")
        except Exception as e:
            print("[proto] ошибка set_random_mode:", e)
        print(f"[proto] режим рандома -> {mode or 'chaos'}")

    @pyqtSlot(str, float)
    def set_mod_chance(self, cat, value):
        try:
            d = _qs_json("random_mod_chances", {})
            if not isinstance(d, dict):
                d = {}
            d[cat] = max(0.0, min(1.0, float(value)))
            _settings().setValue("random_mod_chances", json.dumps(d, ensure_ascii=False))
            print(f"[proto] шанс модов [{cat}] -> {d[cat]:.2f}")
        except Exception as e:
            print("[proto] ошибка set_mod_chance:", e)

    @pyqtSlot(str, bool)
    def set_mod_excluded(self, mod, excluded):
        try:
            lst = _qs_json("random_excluded_mods", [])
            if not isinstance(lst, list):
                lst = []
            if excluded and mod not in lst:
                lst.append(mod)
            if (not excluded) and mod in lst:
                lst.remove(mod)
            _settings().setValue("random_excluded_mods", json.dumps(lst, ensure_ascii=False))
            print(f"[proto] исключение [{mod}] -> {excluded}")
        except Exception as e:
            print("[proto] ошибка set_mod_excluded:", e)

    @pyqtSlot(str, int)
    def apply_rating_feedback(self, values_json, delta):
        """Дообучение по оценке (звёзды): rating_stats[v] += delta — как Randomizer.apply_rating_feedback."""
        try:
            if not delta:
                return
            values = json.loads(values_json) if values_json else []
            if not isinstance(values, list):
                return
            d = _qs_json("random_rating_stats", {})
            if not isinstance(d, dict):
                d = {}
            n = 0
            for v in values:
                if not v:
                    continue
                d[v] = int(d.get(v, 0)) + int(delta)
                n += 1
            _settings().setValue("random_rating_stats", json.dumps(d, ensure_ascii=False))
            print(f"[proto] оценка: delta={delta}, обновлено значений: {n}")
        except Exception as e:
            print("[proto] ошибка apply_rating_feedback:", e)

    @pyqtSlot(str, str, str)
    def track_manual_pick(self, cat, value, chars_json):
        """Ручной выбор: manual_stats[value]++ и связки M:char|X:value — как track_manual_pick."""
        try:
            if not value:
                return
            man = _qs_json("random_manual_stats", {})
            if not isinstance(man, dict):
                man = {}
            man[value] = int(man.get(value, 0)) + 1
            cl = (cat or "").lower()
            if "char" not in cl and "персонаж" not in cl:
                chars = json.loads(chars_json) if chars_json else []
                if isinstance(chars, list):
                    for ch in chars:
                        if ch:
                            k = f"M:{ch}|X:{value}"
                            man[k] = int(man.get(k, 0)) + 1
            _settings().setValue("random_manual_stats", json.dumps(man, ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка track_manual_pick:", e)

    @pyqtSlot(str, str)
    def track_manual_mod(self, mod, pose):
        """Ручное включение мода: manual_stats[mod]++ и mod_pose_stats[P:pose|MOD:mod]++ — как track_manual_mod."""
        try:
            if not mod:
                return
            man = _qs_json("random_manual_stats", {})
            if not isinstance(man, dict):
                man = {}
            man[mod] = int(man.get(mod, 0)) + 1
            _settings().setValue("random_manual_stats", json.dumps(man, ensure_ascii=False))
            if pose:
                mp = _qs_json("random_modpose_stats", {})
                if not isinstance(mp, dict):
                    mp = {}
                k = f"P:{pose}|MOD:{mod}"
                mp[k] = int(mp.get(k, 0)) + 1
                _settings().setValue("random_modpose_stats", json.dumps(mp, ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка track_manual_mod:", e)

    @pyqtSlot(str, bool, str)
    def record_selection(self, value, is_char, chars_json):
        """Рандомный выбор: global_stats[value]++ и synergy_stats[C:char|X:value]++ — как record_selection."""
        try:
            if not value:
                return
            g = _qs_json("random_global_stats", {})
            if not isinstance(g, dict):
                g = {}
            g[value] = int(g.get(value, 0)) + 1
            _settings().setValue("random_global_stats", json.dumps(g, ensure_ascii=False))
            if not is_char:
                chars = json.loads(chars_json) if chars_json else []
                if isinstance(chars, list):
                    syn = _qs_json("random_synergy_stats", {})
                    if not isinstance(syn, dict):
                        syn = {}
                    for ch in chars:
                        if ch:
                            k = f"C:{ch}|X:{value}"
                            syn[k] = int(syn.get(k, 0)) + 1
                    _settings().setValue("random_synergy_stats", json.dumps(syn, ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка record_selection:", e)

    @pyqtSlot(float)
    def set_cfg(self, val):
        global _GEN_CFG
        _GEN_CFG = round(float(val), 1)
        print(f"[proto] CFG -> {_GEN_CFG}")

    @pyqtSlot(int)
    def set_steps(self, val):
        global _GEN_STEPS
        _GEN_STEPS = max(1, int(val))
        print(f"[proto] Steps -> {_GEN_STEPS}")

    @pyqtSlot(result=str)
    def get_gen_config(self):
        """Текущие пути генерации + статус ComfyUI + CFG/Steps."""
        try:
            cfg = {
                "comfy_path": str(_settings().value("comfy_path", _DEFAULT_COMFY_PATH) or ""),
                "save_dir": str(_settings().value("save_dir", os.path.join(_base_dir(), "output")) or ""),
                "comfy_server": _comfy_server(),
                "comfy_running": _comfy_proc is not None,
                "cfg": _GEN_CFG,
                "steps": _GEN_STEPS,
            }
            return json.dumps(cfg, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_gen_config:", e)
            return json.dumps({"comfy_path": "", "save_dir": "", "comfy_running": False, "cfg": _GEN_CFG, "steps": _GEN_STEPS}, ensure_ascii=False)

    @pyqtSlot(result=str)
    def get_pose_sizes(self):
        """Карта персональных размеров по позам: {pose: {w,h}}."""
        try:
            return json.dumps(_qs_json("pose_sizes", {}), ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_pose_sizes:", e)
            return "{}"

    @pyqtSlot(str, int, int)
    def set_pose_size(self, pose, w, h):
        try:
            if not pose:
                return
            m = _qs_json("pose_sizes", {})
            m[pose] = {"w": int(w), "h": int(h)}
            _settings().setValue("pose_sizes", json.dumps(m, ensure_ascii=False))
            print(f"[proto] размер для позы «{pose}» -> {w}x{h}")
        except Exception as e:
            print("[proto] ошибка set_pose_size:", e)

    @pyqtSlot(str)
    def delete_pose_size(self, pose):
        try:
            m = _qs_json("pose_sizes", {})
            if pose in m:
                del m[pose]
                _settings().setValue("pose_sizes", json.dumps(m, ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка delete_pose_size:", e)

    @pyqtSlot(result=str)
    def get_prompt_history(self):
        """История сформированных промптов (персонаж/одежда/поза/моды), последние 200."""
        try:
            items = _qs_json("prompt_history", [])
            return json.dumps(items, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_prompt_history:", e)
            return "[]"

    @pyqtSlot(str, result=str)
    def add_prompt_history(self, entry_json):
        try:
            entry = json.loads(entry_json or "{}")
            items = _qs_json("prompt_history", [])
            new_id = int(time.time() * 1000)
            entry["id"] = new_id
            items.insert(0, entry)
            items = items[:200]
            _settings().setValue("prompt_history", json.dumps(items, ensure_ascii=False))
            return json.dumps({"id": new_id}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка add_prompt_history:", e)
            return json.dumps({"id": None}, ensure_ascii=False)

    @pyqtSlot(str)
    def delete_prompt_history(self, entry_id):
        try:
            eid = int(entry_id)
            items = _qs_json("prompt_history", [])
            items = [x for x in items if x.get("id") != eid]
            _settings().setValue("prompt_history", json.dumps(items, ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка delete_prompt_history:", e)

    @pyqtSlot()
    def clear_prompt_history(self):
        try:
            _settings().setValue("prompt_history", json.dumps([], ensure_ascii=False))
        except Exception as e:
            print("[proto] ошибка clear_prompt_history:", e)


        """Список имён тем + текущая выбранная."""
        try:
            name = str(_settings().value("app_theme", _SEL_THEME) or _SEL_THEME)
            return json.dumps({"list": list(THEMES.keys()), "selected": name}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"list": list(THEMES.keys()), "selected": _SEL_THEME}, ensure_ascii=False)

    @pyqtSlot(str)
    def set_theme(self, name):
        global _SEL_THEME
        if name in THEMES:
            _SEL_THEME = name
            try:
                _settings().setValue("app_theme", name)
            except Exception:
                pass
            print(f"[proto] тема -> {name}")

    @pyqtSlot(result=str)
    def get_stats(self):
        """Статистика из history.sqlite для вкладки Статистика."""
        try:
            _ensure_history_db()
            conn = sqlite3.connect(_history_db_path())
            c = conn.cursor()
            total = c.execute("SELECT COUNT(*) FROM generations").fetchone()[0]
            today = c.execute("SELECT COUNT(*) FROM generations WHERE date(timestamp)=date('now')").fetchone()[0]
            # Топ-10 персонажей
            chars = c.execute("SELECT character, COUNT(*) as cnt FROM generations WHERE character<>'' GROUP BY character ORDER BY cnt DESC LIMIT 10").fetchall()
            # Топ-10 поз
            poses = c.execute("SELECT pose, COUNT(*) as cnt FROM generations WHERE pose<>'' GROUP BY pose ORDER BY cnt DESC LIMIT 10").fetchall()
            # Топ-10 модов (из ui_state JSON -> switches)
            mod_counts = {}
            rows = c.execute("SELECT ui_state FROM generations WHERE ui_state IS NOT NULL AND ui_state<>''").fetchall()
            for (ui,) in rows:
                try:
                    st = json.loads(ui)
                    for sw in (st.get("switches") or []):
                        if sw:
                            mod_counts[sw] = mod_counts.get(sw, 0) + 1
                except Exception:
                    pass
            top_mods = sorted(mod_counts.items(), key=lambda x: -x[1])[:10]
            # Генерации по дням (последние 14 дней)
            daily = c.execute(
                "SELECT date(timestamp) as d, COUNT(*) as cnt FROM generations "
                "WHERE timestamp >= date('now', '-14 days') GROUP BY d ORDER BY d"
            ).fetchall()
            conn.close()
            return json.dumps({
                "total": total, "today": today,
                "top_chars": [{"name": r[0], "count": r[1]} for r in chars],
                "top_poses": [{"name": r[0], "count": r[1]} for r in poses],
                "top_mods": [{"name": r[0], "count": r[1]} for r in top_mods],
                "daily": [{"date": r[0], "count": r[1]} for r in daily],
            }, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка get_stats:", e)
            return json.dumps({"total": 0, "today": 0, "top_chars": [], "top_poses": [], "top_mods": [], "daily": []}, ensure_ascii=False)

    @pyqtSlot(str)
    def set_comfy_path(self, path):
        try:
            _settings().setValue("comfy_path", path or "")
        except Exception as e:
            print("[proto] ошибка set_comfy_path:", e)

    @pyqtSlot(str)
    def set_save_dir(self, path):
        try:
            _settings().setValue("save_dir", path or "")
        except Exception as e:
            print("[proto] ошибка set_save_dir:", e)

    @pyqtSlot(str, result=str)
    def get_save_path(self, selection_json):
        """Папка сохранения для текущего выбора (как app.get_save_path)."""
        try:
            sel = json.loads(selection_json) if selection_json else {}
            if not isinstance(sel, dict):
                sel = {}
            return _build_save_path(sel)
        except Exception as e:
            print("[proto] ошибка get_save_path:", e)
            fallback = os.path.join(_base_dir(), "output")
            try:
                os.makedirs(fallback, exist_ok=True)
            except Exception:
                pass
            return fallback

    @pyqtSlot(result=str)
    def toggle_comfy(self):
        """Запуск/остановка ComfyUI — порт app.toggle_comfy."""
        global _comfy_proc
        try:
            if _comfy_proc is not None:
                try:
                    if sys.platform == "win32":
                        subprocess.call(["taskkill", "/F", "/T", "/PID", str(_comfy_proc.pid)], creationflags=0x08000000)
                    else:
                        _comfy_proc.terminate()
                except Exception as e:
                    print("[proto] не удалось остановить ComfyUI:", e)
                _comfy_proc = None
                return json.dumps({"running": False, "msg": "ComfyUI остановлен"}, ensure_ascii=False)
            bat_path = str(_settings().value("comfy_path", _DEFAULT_COMFY_PATH) or _DEFAULT_COMFY_PATH)
            if os.path.exists(bat_path):
                creationflags = 0x08000000 if sys.platform == "win32" else 0
                _comfy_proc = subprocess.Popen(bat_path, cwd=os.path.dirname(bat_path), creationflags=creationflags, shell=True)
                return json.dumps({"running": True, "msg": "ComfyUI запущен"}, ensure_ascii=False)
            return json.dumps({"running": False, "msg": "Файл ComfyUI не найден: " + bat_path}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка toggle_comfy:", e)
            return json.dumps({"running": _comfy_proc is not None, "msg": "Ошибка: " + str(e)}, ensure_ascii=False)

    @pyqtSlot(str)
    def set_comfy_server(self, server):
        try:
            _settings().setValue("comfy_server", (server or "").strip() or _DEFAULT_COMFY_SERVER)
        except Exception as e:
            print("[proto] ошибка set_comfy_server:", e)

    @pyqtSlot(str, result=str)
    def start_generation(self, payload):
        """Собирает промт и ставит задание в очередь ComfyUI (порт ComfyAPI.send)."""
        try:
            data = json.loads(payload or "{}")
            sel = data.get("selection", {}) or {}
            color = data.get("color") or _SEL_COLOR or "None"
            mods = data.get("mods", []) or []
            pr = compose_prompt(sel, color, mods)
            prompt = pr.get("prompt", "")
            neg = pr.get("negative", DEFAULT_NEG)
            w = int(data.get("w") or _GEN_W or 832)
            h = int(data.get("h") or _GEN_H or 1216)
            ckpt = _SEL_CKPT or ""
            seed = random.randint(1, 10**15)
            wf = _build_workflow(prompt, neg, w, h, ckpt, seed=seed, steps=_GEN_STEPS, cfg=_GEN_CFG)
            client_id = str(data.get("client_id") or "ponyproto")
            body = json.dumps({"prompt": wf, "client_id": client_id}).encode("utf-8")
            req = urllib.request.Request(_comfy_server() + "/prompt", data=body)
            with urllib.request.urlopen(req, timeout=10) as r:
                res = json.loads(r.read())
            pid = res.get("prompt_id", "")
            save_dir = _build_save_path(sel)
            if pid:
                _pending_gens[pid] = {"prompt": prompt, "neg": neg, "selection": sel, "mods": mods, "w": w, "h": h, "seed": seed}
            return json.dumps({"prompt_id": pid, "save_dir": save_dir}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка start_generation:", e)
            return json.dumps({"error": str(e)}, ensure_ascii=False)

    @pyqtSlot(str, str, result=str)
    def poll_generation(self, pid, save_dir):
        """Статус задания + сохранение результата (порт check_status + get_img)."""
        try:
            if not pid:
                return json.dumps({"status": "error"}, ensure_ascii=False)
            srv = _comfy_server()
            status = "missing"
            try:
                with urllib.request.urlopen(srv + "/history/" + pid, timeout=8) as r:
                    hist = json.loads(r.read())
                if pid in hist:
                    status = "done"
            except Exception:
                pass
            if status != "done":
                try:
                    with urllib.request.urlopen(srv + "/queue", timeout=8) as r:
                        q = json.loads(r.read())
                    for it in q.get("queue_running", []):
                        if str(it[1]) == str(pid):
                            status = "running"
                    for it in q.get("queue_pending", []):
                        if str(it[1]) == str(pid):
                            status = "pending"
                except Exception:
                    pass
                return json.dumps({"status": status}, ensure_ascii=False)
            saved = ""
            try:
                with urllib.request.urlopen(srv + "/history/" + pid, timeout=8) as r:
                    hist = json.loads(r.read())
                outs = (hist.get(pid, {}) or {}).get("outputs", {}) or {}
                for _nid, od in outs.items():
                    imgs = od.get("images") or []
                    if imgs:
                        img = imgs[0]
                        url = (
                            srv + "/view?filename=" + urllib.parse.quote(img["filename"])
                            + "&type=" + str(img.get("type", "output"))
                            + "&subfolder=" + urllib.parse.quote(img.get("subfolder", ""))
                        )
                        with urllib.request.urlopen(url, timeout=20) as ir:
                            blob = ir.read()
                        os.makedirs(save_dir, exist_ok=True)
                        fn = os.path.join(save_dir, "gen_" + str(int(time.time())) + "_" + img["filename"])
                        with open(fn, "wb") as fh:
                            fh.write(blob)
                        saved = fn
                        ctx = _pending_gens.pop(pid, None)
                        if ctx:
                            _record_generation(fn, ctx)
                        break
            except Exception as e:
                print("[proto] ошибка сохранения результата:", e)
            return json.dumps({"status": "done", "saved": saved}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка poll_generation:", e)
            return json.dumps({"status": "error"}, ensure_ascii=False)

    @pyqtSlot()
    def interrupt_generation(self):
        try:
            req = urllib.request.Request(_comfy_server() + "/interrupt", data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=5):
                pass
        except Exception as e:
            print("[proto] ошибка interrupt_generation:", e)

    @pyqtSlot(result=str)
    def gallery_filters(self):
        """Различные персонажи и позы из истории — для выпадающих фильтров."""
        try:
            _ensure_history_db()
            conn = sqlite3.connect(_history_db_path())
            chars = [r[0] for r in conn.execute("SELECT DISTINCT character FROM generations WHERE character <> '' ORDER BY character")]
            poses = [r[0] for r in conn.execute("SELECT DISTINCT pose FROM generations WHERE pose <> '' ORDER BY pose")]
            conn.close()
            return json.dumps({"characters": chars, "poses": poses}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка gallery_filters:", e)
            return json.dumps({"characters": [], "poses": []}, ensure_ascii=False)

    @pyqtSlot(str, result=str)
    def gallery_page(self, filters_json):
        """Страница истории с фильтром по персонажу/позе/избранному — порт GalleryLoaderThread.run."""
        try:
            _ensure_history_db()
            f = json.loads(filters_json or "{}")
            char_f = (f.get("char") or "").strip()
            pose_f = (f.get("pose") or "").strip()
            favs_only = bool(f.get("favs"))
            page = int(f.get("page") or 0)
            page_size = int(f.get("page_size") or 24)
            conn = sqlite3.connect(_history_db_path())
            c = conn.cursor()
            cond = ["1=1"]
            params = []
            if char_f:
                cond.append("character LIKE ?")
                params.append("%" + char_f + "%")
            if pose_f:
                cond.append("pose LIKE ?")
                params.append("%" + pose_f + "%")
            if favs_only:
                cond.append("is_favorite = 1")
            where = " AND ".join(cond)
            total = c.execute("SELECT COUNT(*) FROM generations WHERE " + where, params).fetchone()[0]
            offset = page * page_size
            rows = c.execute(
                "SELECT filepath, is_favorite, rating, character, pose FROM generations WHERE "
                + where + " ORDER BY timestamp DESC LIMIT ? OFFSET ?",
                params + [page_size, offset],
            ).fetchall()
            conn.close()
            items = []
            for filepath, is_fav, rating, character, pose in rows:
                exists = bool(filepath) and os.path.exists(filepath)
                items.append({
                    "filepath": filepath or "",
                    "character": character or "",
                    "pose": pose or "",
                    "is_favorite": bool(is_fav),
                    "rating": int(rating or 0),
                    "exists": exists,
                    "thumb": _thumb_data_uri(filepath) if exists else "",
                })
            pages = max(1, (total + page_size - 1) // page_size)
            return json.dumps({"total": total, "page": page, "pages": pages, "items": items}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка gallery_page:", e)
            return json.dumps({"total": 0, "page": 0, "pages": 1, "items": []}, ensure_ascii=False)

    @pyqtSlot(str, result=str)
    def gallery_full_image(self, filepath):
        try:
            if filepath and os.path.exists(filepath):
                return _thumb_data_uri(filepath, box=1024)
            return ""
        except Exception as e:
            print("[proto] ошибка gallery_full_image:", e)
            return ""

    @pyqtSlot(str, result=str)
    def gallery_open_external(self, filepath):
        """Открыть файл в системном просмотрщике изображений (отдельное окно ОС)."""
        try:
            if not filepath or not os.path.exists(filepath):
                return json.dumps({"ok": False, "msg": "Файл не найден"}, ensure_ascii=False)
            if sys.platform == "win32":
                os.startfile(filepath)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", filepath])
            else:
                subprocess.Popen(["xdg-open", filepath])
            return json.dumps({"ok": True}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка gallery_open_external:", e)
            return json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False)

    @pyqtSlot(str, bool)
    def gallery_set_favorite(self, filepath, fav):
        try:
            conn = sqlite3.connect(_history_db_path())
            conn.execute("UPDATE generations SET is_favorite=? WHERE filepath=?", (1 if fav else 0, filepath))
            conn.commit()
            conn.close()
        except Exception as e:
            print("[proto] ошибка gallery_set_favorite:", e)

    @pyqtSlot(str, int, result=str)
    def gallery_set_rating(self, filepath, n):
        """Оценка 1..5 + обучение рандомайзера — порт on_star_clicked + apply_rating_feedback."""
        try:
            conn = sqlite3.connect(_history_db_path())
            c = conn.cursor()
            row = c.execute("SELECT rating, ui_state FROM generations WHERE filepath=?", (filepath,)).fetchone()
            old = int((row[0] if row else 0) or 0)
            ui_state = {}
            if row and row[1]:
                try:
                    ui_state = json.loads(row[1])
                except Exception:
                    ui_state = {}
            if n == old:
                n = 0
            c.execute("UPDATE generations SET rating=? WHERE filepath=?", (n, filepath))
            conn.commit()
            conn.close()

            def _score(s):
                return 0 if not s else int(s) - 3

            delta = _score(n) - _score(old)
            if delta:
                SKIP = ("quality", "стил", "качест")
                vals = []
                for cat, val in (ui_state.get("combos", {}) or {}).items():
                    if val and not any(s in str(cat).lower() for s in SKIP):
                        vals.append(val)
                for m in (ui_state.get("switches", []) or []):
                    if m:
                        vals.append(m)
                d = _qs_json("random_rating_stats", {})
                if not isinstance(d, dict):
                    d = {}
                for v in vals:
                    d[v] = int(d.get(v, 0)) + delta
                _settings().setValue("random_rating_stats", json.dumps(d, ensure_ascii=False))
            return json.dumps({"rating": n}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка gallery_set_rating:", e)
            return json.dumps({"rating": 0}, ensure_ascii=False)

    @pyqtSlot(str, result=str)
    def gallery_delete(self, filepaths_json):
        """Удаление выбранных (БД + файлы) — порт delete_selected."""
        try:
            paths = json.loads(filepaths_json or "[]")
            if not isinstance(paths, list):
                paths = []
            conn = sqlite3.connect(_history_db_path())
            for fp in paths:
                try:
                    conn.execute("DELETE FROM generations WHERE filepath=?", (fp,))
                except Exception:
                    pass
                try:
                    if fp and os.path.exists(fp):
                        os.remove(fp)
                except Exception:
                    pass
            conn.commit()
            conn.close()
            return json.dumps({"deleted": len(paths)}, ensure_ascii=False)
        except Exception as e:
            print("[proto] ошибка gallery_delete:", e)
            return json.dumps({"deleted": 0}, ensure_ascii=False)

    @pyqtSlot(str, result=str)
    def gallery_repeat(self, filepath):
        """ui_state выбранной генерации — для восстановления выбора (порт repeat_prompt)."""
        try:
            conn = sqlite3.connect(_history_db_path())
            row = conn.execute("SELECT ui_state FROM generations WHERE filepath=?", (filepath,)).fetchone()
            conn.close()
            if row and row[0]:
                return row[0]
            return "{}"
        except Exception as e:
            print("[proto] ошибка gallery_repeat:", e)
            return "{}"


def main():
    app = QApplication(sys.argv)

    win = QMainWindow()
    win.setWindowTitle("PonyXL Studio — Прототип (WebEngine 1:1)")
    win.resize(1280, 820)

    view = QWebEngineView()
    channel = QWebChannel()
    bridge = Bridge()
    channel.registerObject("bridge", bridge)
    view.page().setWebChannel(channel)

    here = os.path.dirname(os.path.abspath(__file__))
    html_path = os.path.join(here, "proto.html")
    view.load(QUrl.fromLocalFile(html_path))

    win.setCentralWidget(view)
    # держим ссылки, чтобы их не собрал GC
    win._view = view
    win._channel = channel
    win._bridge = bridge
    win.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
