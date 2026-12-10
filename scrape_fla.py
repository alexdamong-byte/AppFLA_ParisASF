"""
Scraper pour la nouvelle plateforme FLA (football-loisir-amateur.fr).
Remplace bot_fla.py + calendrier_fla.py, qui ciblaient l'ancien site
(football-loisir-amateur.com), désormais hors service pour cette saison.

Produit trois fichiers JSON + calendrier.ics :
- matches.json (calendrier Paris ASF, Coupe incluse)
- classement.json (classement complet du championnat)
- championnat_matchs.json (toutes les rencontres jouées et à venir de la poule)
"""
import requests, re, json
from bs4 import BeautifulSoup

BASE = "https://football-loisir-amateur.fr"
TEAM_ID = 265          # PARIS ASF — à changer si l'ID change d'une saison à l'autre
CHAMPIONSHIP_ID = 25   # 4ème division A — idem
SEASON_ID = 2
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

MOIS = {"janv":1,"févr":2,"mars":3,"avr":4,"mai":5,"juin":6,"juil":7,"août":8,
        "sept":9,"oct":10,"nov":11,"déc":12}
JOURS = "lun|mar|mer|jeu|ven|sam|dim"

def paris_offset(dt):
    """Retourne '+02:00' (été) ou '+01:00' (hiver) pour une date Europe/Paris,
    selon la règle UE (dernier dimanche de mars à dernier dimanche d'octobre)."""
    import datetime as _dt
    def dernier_dimanche(annee, mois):
        d = _dt.date(annee, mois, 1)
        d = (d.replace(month=mois % 12 + 1, day=1) if mois < 12 else _dt.date(annee + 1, 1, 1)) - _dt.timedelta(days=1)
        while d.weekday() != 6: d -= _dt.timedelta(days=1)
        return d
    debut_ete = dernier_dimanche(dt.year, 3)
    fin_ete = dernier_dimanche(dt.year, 10)
    return "+02:00" if debut_ete <= dt.date() < fin_ete else "+01:00"

def get_text_lines(url):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    text = soup.get_text("\n")
    return [l.strip() for l in text.split("\n") if l.strip()], soup

def _extract_matches_from_section(section):
    mois_alt = "|".join(MOIS)
    pat = re.compile(
        r"(Coupe|Championnat)\s+(.*?)\s+(?:Domicile|Extérieur)\s+"
        r"(Reçoit|Se déplace chez)\s+(.*?)\s+"
        rf"(?:{JOURS})\.\s*(\d{{1,2}})\s+({mois_alt})\.?\s+(\d{{4}})[\s·]+"
        r"(\d{1,2})h(\d{2})(?:[\s·]+(.*?))?\s+"
        r"(?:(\d+)\s*[–-]\s*(\d+)\s*[VDN]|À jouer|Reporté|A jouer)"
    )
    found = []
    for m in pat.finditer(section):
        comp_type, comp_name, sens, opponent, d, mo, y, hh, mm, venue, own, opp = m.groups()
        venue = re.sub(r"\s*\(ouvre l'itinéraire.*?\)\s*$", "", (venue or "")).strip()
        recoit = (sens == "Reçoit")
        date_iso = f"{y}-{MOIS[mo]:02d}-{int(d):02d}T{int(hh):02d}:{mm}:00"
        if own is not None:
            own, opp = int(own), int(opp)
            score = [own, opp] if recoit else [opp, own]
            statut = "past"
        else:
            score, statut = None, "upcoming"
        journee_m = re.search(r"Journée\s*(\d+)", comp_name)
        found.append({
            "competition": comp_type, "competition_nom": comp_name.strip(" —"),
            "journee": int(journee_m.group(1)) if journee_m else None,
            "domicile": "PARIS ASF" if recoit else opponent.strip(),
            "exterieur": opponent.strip() if recoit else "PARIS ASF",
            "date": date_iso, "venue": venue or "Lieu à confirmer", "score": score, "statut": statut,
        })
    return found

def parse_matches():
    lines, soup = get_text_lines(f"{BASE}/teams/{TEAM_ID}")
    text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    try:
        start = text.index("Toutes les rencontres de la saison")
    except ValueError:
        raise RuntimeError("Section 'Toutes les rencontres de la saison' introuvable — le site a peut-être changé.")

    if "Matchs à venir" in text[start:]:
        end = text.index("Matchs à venir", start)
        main_section = text[start:end]
        tail_section = text[end:]
    else:
        main_section = text[start:]
        tail_section = ""

    matches = _extract_matches_from_section(main_section)

    # Si une rencontre (ex. TECHNIP) figure après "Matchs à venir" ou n'a pas été captée dans la section principale, on la récupère aussi
    seen = {source_id(x) for x in matches}
    for extra in _extract_matches_from_section(tail_section):
        sid = source_id(extra)
        if sid not in seen:
            seen.add(sid)
            matches.append(extra)

    return matches

def parse_classement():
    _, soup = get_text_lines(f"{BASE}/championships/{CHAMPIONSHIP_ID}/rankings?season={SEASON_ID}")
    table = soup.find("table")
    if not table:
        raise RuntimeError("Tableau de classement introuvable — le site a peut-être changé.")

    headers = [th.get_text(strip=True).lower() for th in table.find_all("th")]

    def get_col_idx(candidates, fallback):
        for idx, h in enumerate(headers):
            if h in candidates:
                return idx
        return fallback

    idx_equipe = get_col_idx(["équipe", "equipe"], 1)
    idx_pts    = get_col_idx(["points", "pts"], 2)
    idx_j      = get_col_idx(["j", "joues", "joués"], 4)
    idx_g      = get_col_idx(["g", "gagnes", "gagnés"], 5)
    idx_n      = get_col_idx(["n", "nuls"], 6)
    idx_p      = get_col_idx(["p", "perdus"], 7)

    def to_int(val):
        val = val.strip()
        return int(val) if val.lstrip("-").isdigit() else 0

    rows = []
    for tr in table.find_all("tr")[1:]:  # skip header
        cells = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(cells) <= max(idx_equipe, idx_pts, idx_j, idx_g, idx_n, idx_p):
            continue
        rows.append({
            "equipe": cells[idx_equipe],
            "points": to_int(cells[idx_pts]),
            "joues": to_int(cells[idx_j]),
            "gagnes": to_int(cells[idx_g]),
            "nuls": to_int(cells[idx_n]),
            "perdus": to_int(cells[idx_p]),
        })
    return rows

def parse_championnat_matchs(equipes_poule):
    """Récupère l'ensemble des rencontres de toutes les équipes du championnat
    avec leurs dates exactes depuis les pages d'équipes (/teams/{id}) et/ou /journees."""
    all_matches = {}
    mois_alt = "|".join(MOIS)
    norm_key = lambda s: re.sub(r"[^A-Z0-9]", "", (s or "").upper())

    equipes_triees = sorted({e.strip() for e in equipes_poule if e.strip()}, key=len, reverse=True)
    equipes_map = {norm_key(e): e for e in equipes_triees}

    # 1. Collecte des liens /teams/{id} depuis la page du classement et la page des journées
    team_urls = {}
    for page_url in (
        f"{BASE}/championships/{CHAMPIONSHIP_ID}/rankings?season={SEASON_ID}",
        f"{BASE}/championships/{CHAMPIONSHIP_ID}/journees?season={SEASON_ID}",
    ):
        try:
            _, s_page = get_text_lines(page_url)
            for a in s_page.find_all("a", href=True):
                m_href = re.search(r"/teams/(\d+)", a["href"])
                if not m_href:
                    continue
                tid = int(m_href.group(1))
                txt_a = a.get_text(" ", strip=True)
                nk = norm_key(txt_a)
                if nk in equipes_map:
                    team_urls[equipes_map[nk]] = tid
                else:
                    # Cherche dans le texte parent ou voisin si le lien est sur une icône/badge
                    parent_txt = a.parent.get_text(" ", strip=True) if a.parent else ""
                    for eq in equipes_triees:
                        if eq.upper() in txt_a.upper() or eq.upper() in parent_txt.upper():
                            team_urls.setdefault(eq, tid)
                            break
        except Exception:
            continue

    # Assure la présence de PARIS ASF
    for eq in equipes_triees:
        if norm_key(eq) == "PARISASF":
            team_urls.setdefault(eq, TEAM_ID)

    # 2. Extraction fiable depuis chaque page /teams/{id} (chaque match y a sa propre date exacte)
    pat_team = re.compile(
        r"(Coupe|Championnat)\s+(.*?)\s+(?:Domicile|Extérieur)\s+"
        r"(Reçoit|Se déplace chez)\s+(.*?)\s+"
        rf"(?:{JOURS})\.\s*(\d{{1,2}})\s+({mois_alt})\.?\s+(\d{{4}})[\s·]+"
        r"(\d{1,2})h(\d{2})(?:[\s·]+(.*?))?\s+"
        r"(?:(\d+)\s*[–-]\s*(\d+)\s*[VDN]|À jouer|Reporté|A jouer)"
    )

    for eq_nom, tid in team_urls.items():
        try:
            _, s_team = get_text_lines(f"{BASE}/teams/{tid}")
            txt_t = re.sub(r"\s+", " ", s_team.get_text(" ")).strip()
            st_i = txt_t.index("Toutes les rencontres de la saison") if "Toutes les rencontres de la saison" in txt_t else 0
            sec = txt_t[st_i:]
            for m in pat_team.finditer(sec):
                comp_type, comp_name, sens, opponent, d, mo, y, hh, mm, venue, own, opp = m.groups()
                if comp_type != "Championnat":
                    continue
                opp_clean = opponent.strip()
                opp_key = norm_key(opp_clean)
                opp_canon = equipes_map.get(opp_key, opp_clean)
                recoit = (sens == "Reçoit")
                dom = eq_nom if recoit else opp_canon
                ext = opp_canon if recoit else eq_nom
                date_iso = f"{y}-{MOIS[mo]:02d}-{int(d):02d}T{int(hh):02d}:{mm}:00"
                if own is not None:
                    own_i, opp_i = int(own), int(opp)
                    score = [own_i, opp_i] if recoit else [opp_i, own_i]
                    statut = "past"
                else:
                    score, statut = None, "upcoming"
                jm = re.search(r"Journée\s*(\d+)", comp_name)
                j_num = int(jm.group(1)) if jm else None
                key = f"{j_num or ''}|{norm_key(dom)}|{norm_key(ext)}"
                entry = {
                    "journee": j_num,
                    "domicile": dom,
                    "exterieur": ext,
                    "date": date_iso,
                    "score": score,
                    "statut": statut,
                }
                prev = all_matches.get(key)
                if not prev:
                    all_matches[key] = entry
                else:
                    if entry.get("date") and (not prev.get("date") or prev["date"].endswith("T00:00:00")):
                        prev["date"] = entry["date"]
                    if prev.get("score") is None and entry.get("score") is not None:
                        prev["score"] = entry["score"]
                        prev["statut"] = "past"
        except Exception:
            continue

    # 3. Complément via /journees?season=2&journee=N pour les rencontres non couvertes par les liens d'équipes
    date_pat = re.compile(rf"(?:{JOURS})\.\s*(\d{{1,2}})\s+({mois_alt})\.?\s+(\d{{4}})")
    time_pat = re.compile(r"(\d{1,2})h(\d{2})")
    score_inline_pat = re.compile(r"^(\d+)\s*[–-]\s*(\d+)$")

    for j_num in range(1, 27):
        try:
            lines_j, _ = get_text_lines(f"{BASE}/championships/{CHAMPIONSHIP_ID}/journees?season={SEASON_ID}&journee={j_num}")
            current_date = ""
            i = 0
            while i < len(lines_j):
                line = lines_j[i]
                dm = date_pat.search(line)
                if dm and len(line) < 40:
                    d, mo, y = dm.groups()
                    current_date = f"{y}-{MOIS[mo]:02d}-{int(d):02d}"
                    i += 1
                    continue

                nk = norm_key(line)
                if nk in equipes_map:
                    dom = equipes_map[nk]
                    window = lines_j[i+1 : i+7]
                    ext = None
                    score = None
                    heure = ""
                    date_match = current_date
                    consumed = 1
                    for offset, w in enumerate(window, start=1):
                        dm_w = date_pat.search(w)
                        if dm_w:
                            d, mo, y = dm_w.groups()
                            date_match = f"{y}-{MOIS[mo]:02d}-{int(d):02d}"
                        tm_w = time_pat.search(w)
                        if tm_w:
                            heure = f"T{int(tm_w.group(1)):02d}:{tm_w.group(2)}:00"
                        sm = score_inline_pat.match(w)
                        if sm:
                            score = [int(sm.group(1)), int(sm.group(2))]
                            continue
                        w_nk = norm_key(w)
                        if w_nk in equipes_map and equipes_map[w_nk] != dom:
                            ext = equipes_map[w_nk]
                            consumed = offset + 1
                            if offset < len(window):
                                sm_after = score_inline_pat.match(window[offset])
                                if sm_after:
                                    score = [int(sm_after.group(1)), int(sm_after.group(2))]
                                    consumed += 1
                            break
                    if ext:
                        d_iso = (date_match + (heure or "T00:00:00")) if date_match else ""
                        key = f"{j_num}|{norm_key(dom)}|{norm_key(ext)}"
                        if key not in all_matches:
                            all_matches[key] = {
                                "journee": j_num,
                                "domicile": dom,
                                "exterieur": ext,
                                "date": d_iso,
                                "score": score,
                                "statut": "past" if score is not None else "upcoming",
                            }
                        current_date = ""
                        i += consumed
                        continue
                i += 1
        except Exception:
            continue

    res = list(all_matches.values())
    res.sort(key=lambda x: (x["journee"] or 999, x["date"] or ""))
    return res

def source_id(m):
    # Même formule que côté front (index.html) pour pouvoir relier les deux.
    return f"{m['competition']}|{m['domicile']}|{m['exterieur']}|{m['date']}"

def sync_to_supabase(matches):
    import os
    url = (os.environ.get("SUPABASE_URL") or "").strip().strip('"').strip("'").rstrip("/")
    key = (os.environ.get("SUPABASE_SERVICE_KEY") or "").strip().strip('"').strip("'")
    if not url or not key:
        print("⚠️  SUPABASE_URL / SUPABASE_SERVICE_KEY absents — synchro Supabase ignorée.")
        return
    if not url.startswith("http"):
        print(f"❌ SUPABASE_URL invalide (doit commencer par https://) — valeur actuelle : {len(url)} caractère(s), ne commence pas par http.")
        return
    headers = {
        "apikey": key, "Authorization": f"Bearer {key}",
        "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates",
    }
    saison_id = None
    try:
        r = requests.get(f"{url}/rest/v1/saisons?active=eq.true&select=id", headers=headers, timeout=15)
        rows = r.json()
        if rows: saison_id = rows[0]["id"]
    except Exception as e:
        print("⚠️  Récupération de la saison active impossible :", e)

    payload = []
    for m in matches:
        if not m["date"]:
            continue
        payload.append({
            "source_id": source_id(m),
            "saison_id": saison_id,
            "competition": "coupe" if m["competition"] == "Coupe" else "championnat",
            "date_heure": m["date"] + paris_offset(__import__("datetime").datetime.fromisoformat(m["date"])),
            "equipe_domicile": m["domicile"],
            "equipe_exterieur": m["exterieur"],
            "adresse_stade": m["venue"],
            "score_domicile": m["score"][0] if m["score"] else None,
            "score_exterieur": m["score"][1] if m["score"] else None,
            "statut": "termine" if m["statut"] == "past" else "a_venir",
        })
    if not payload:
        print("⚠️  Aucun match avec date valide à synchroniser."); return
    r = requests.post(f"{url}/rest/v1/matchs?on_conflict=source_id", headers=headers, json=payload, timeout=30)
    if r.status_code in (200, 201):
        print(f"✅ {len(payload)} matchs synchronisés dans Supabase")
    else:
        print(f"❌ Erreur synchro Supabase ({r.status_code}) : {r.text[:500]}")

def _ics_escape(s):
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

def _ics_fold(line):
    """Replie les lignes de plus de 75 octets (RFC 5545)."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not parts else 74):
            parts.append(cur); cur = b
        else:
            cur += b
    parts.append(cur)
    return "\r\n ".join(p.decode("utf-8") for p in parts)

def generate_ics(matches, path="calendrier.ics"):
    import hashlib
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Paris ASF//Calendrier FLA//FR",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Paris ASF",
        "X-WR-TIMEZONE:Europe/Paris", "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H",
    ]
    n = 0
    for m in matches:
        if not m.get("date"):
            continue
        local = datetime.fromisoformat(m["date"])
        off_h = int(paris_offset(local)[1:3])
        debut = (local - timedelta(hours=off_h)).strftime("%Y%m%dT%H%M%SZ")
        fin = (local - timedelta(hours=off_h) + timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ")
        titre = f"{m['domicile']} - {m['exterieur']}"
        if m.get("score"):
            titre += f" ({m['score'][0]}-{m['score'][1]})"
        if m["competition"] == "Coupe":
            titre = "🏆 " + titre
        uid = hashlib.sha1(source_id(m).encode("utf-8")).hexdigest() + "@paris-asf"
        lines += [
            "BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{now}", f"DTSTART:{debut}", f"DTEND:{fin}",
            f"SUMMARY:{_ics_escape(titre)}", f"LOCATION:{_ics_escape(m.get('venue'))}",
            f"DESCRIPTION:{_ics_escape(m.get('competition_nom') or m['competition'])}",
            "END:VEVENT",
        ]
        n += 1
    lines.append("END:VCALENDAR")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(_ics_fold(l) for l in lines) + "\r\n")
    print(f"✅ {n} événements écrits dans {path}")

if __name__ == "__main__":
    matches = parse_matches()
    with open("matches.json", "w", encoding="utf-8") as f:
        json.dump(matches, f, ensure_ascii=False, indent=2)
    print(f"✅ {len(matches)} matchs écrits dans matches.json")
    generate_ics(matches)
    sync_to_supabase(matches)

    classement = parse_classement()
    with open("classement.json", "w", encoding="utf-8") as f:
        json.dump(classement, f, ensure_ascii=False, indent=2)
    print(f"✅ {len(classement)} équipes écrites dans classement.json")

    equipes_poule = [r["equipe"] for r in classement]
    champ_matchs = parse_championnat_matchs(equipes_poule)
    with open("championnat_matchs.json", "w", encoding="utf-8") as f:
        json.dump(champ_matchs, f, ensure_ascii=False, indent=2)
    print(f"✅ {len(champ_matchs)} matchs de championnat écrits dans championnat_matchs.json")

    # Sécurité : complète matches.json avec les matchs de championnat de PARIS ASF présents dans champ_matchs
    norm_team = lambda s: re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    existing_keys = {
        (m.get("journee"), norm_team(m.get("domicile")), norm_team(m.get("exterieur")))
        for m in matches
    }
    added_from_champ = 0
    for cm in champ_matchs:
        dom = cm.get("domicile") or ""
        ext = cm.get("exterieur") or ""
        if "PARISASF" not in (norm_team(dom), norm_team(ext)):
            continue
        k = (cm.get("journee"), norm_team(dom), norm_team(ext))
        if k not in existing_keys and cm.get("date"):
            j_num = cm.get("journee")
            matches.append({
                "competition": "Championnat",
                "competition_nom": f"Journée {j_num}" if j_num else "Championnat",
                "journee": j_num,
                "domicile": dom,
                "exterieur": ext,
                "date": cm["date"],
                "venue": "Lieu à confirmer",
                "score": cm.get("score"),
                "statut": cm.get("statut") or ("past" if cm.get("score") else "upcoming"),
            })
            existing_keys.add(k)
            added_from_champ += 1
    if added_from_champ:
        with open("matches.json", "w", encoding="utf-8") as f:
            json.dump(matches, f, ensure_ascii=False, indent=2)
        print(f"➕ {added_from_champ} match(s) de PARIS ASF récupéré(s) depuis championnat_matchs.json dans matches.json")
