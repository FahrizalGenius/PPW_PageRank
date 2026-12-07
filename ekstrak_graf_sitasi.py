#!/usr/bin/env python3
"""
ekstrak_graf_sitasi.py — Ekstraksi Referensi & Pembuatan Graf Sitasi / Ko-Sitasi SLR.

Alur kerja:
  1. Membaca `hasil_gabungan.csv` dari folder target (bawaan: `hasil_slr/coba`).
  2. Mengambil daftar referensi (`referenced_works`) dan jumlah sitasi global (`cited_by_count`)
     untuk setiap paper menggunakan OpenAlex API (batch per 50 DOI + fallback pencarian judul)
     serta fallback Semantic Scholar / Crossref jika diperlukan.
  3. Menyelesaikan metadata seluruh paper referensi (judul, DOI, tahun, jurnal, sitasi global).
  4. Membangun graf:
     - Graf Sitasi Paper-ke-Paper (Directed: Paper SLR -> Paper Referensi & Sitasi Internal)
     - Graf Ko-Sitasi Paper (Undirected Weighted: pasangan paper yang sering disitasi bersamaan)
     - Graf Ko-Sitasi Jurnal & Peringkat Jurnal Bersitasi Tinggi
  5. Menyimpan CSV ringkasan, berkas `.graphml`, gambar PNG beresolusi tinggi,
     graf interaktif HTML (PyVis), serta dashboard ringkasan HTML di folder output.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx
import pandas as pd
import requests
from pyvis.network import Network


OPENALEX_WORKS_URL = "https://api.openalex.org/works"
S2_PAPER_URL = "https://api.semanticscholar.org/graph/v1/paper"
CROSSREF_URL = "https://api.crossref.org/works"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def norm_doi(doi: str) -> str:
    if not doi:
        return ""
    doi = str(doi).strip().lower()
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi)
    return doi.strip()


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def short_label(title: str, authors: str = "", year: str | int = "", max_title: int = 34) -> str:
    first_author = ""
    if authors:
        first_author = authors.split(";")[0].split(",")[0].strip()
    yr = str(year or "").strip()
    t = (title or "Untitled").strip()
    if len(t) > max_title:
        t = t[: max_title - 3].rstrip() + "..."
    prefix = f"{first_author} ({yr})" if first_author and yr else (first_author or yr)
    return f"{prefix}: {t}" if prefix else t


def cache_get(cache_dir: Path, key: str):
    p = cache_dir / f"{hashlib.md5(key.encode('utf-8')).hexdigest()}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def cache_put(cache_dir: Path, key: str, data) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / f"{hashlib.md5(key.encode('utf-8')).hexdigest()}.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def request_json(
    session: requests.Session,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    pause: float = 0.12,
    tries: int = 4,
):
    for attempt in range(tries):
        try:
            resp = session.get(url, params=params, headers=headers, timeout=45)
            if resp.status_code == 200:
                time.sleep(pause)
                return resp.json()
            if resp.status_code == 403:
                return {"__forbidden__": True}
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(8, 1.5 * (2 ** attempt)))
                continue
            return None
        except requests.RequestException:
            time.sleep(min(6, 1.5 * (2 ** attempt)))
    return None


def parse_openalex_work(work: dict) -> dict:
    oa_id = (work.get("id") or "").replace("https://openalex.org/", "")
    doi = norm_doi(work.get("doi") or "")
    title = work.get("display_name") or work.get("title") or ""
    year = work.get("publication_year") or ""
    primary_loc = work.get("primary_location") or {}
    source = primary_loc.get("source") or {}
    journal = source.get("display_name") or ""
    authors_list = []
    for a in (work.get("authorships") or [])[:8]:
        name = (a.get("author") or {}).get("display_name") or ""
        if name:
            authors_list.append(name)
    refs = [
        r.replace("https://openalex.org/", "")
        for r in (work.get("referenced_works") or [])
        if r
    ]
    return {
        "openalex_id": oa_id,
        "doi": doi,
        "title": title,
        "year": str(year) if year else "",
        "journal": journal,
        "authors": "; ".join(authors_list),
        "cited_by_count": int(work.get("cited_by_count") or 0),
        "referenced_works": refs,
    }


def fetch_openalex_by_dois(
    session: requests.Session,
    dois: list[str],
    email: str,
    cache_dir: Path,
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    unique_dois = sorted({norm_doi(d) for d in dois if norm_doi(d)})
    todo = []
    for d in unique_dois:
        cached = cache_get(cache_dir, f"oa_doi|{d}")
        if cached is not None:
            if cached:
                results[d] = cached
        else:
            todo.append(d)

    log(f"OpenAlex: mengambil metadata & referensi untuk {len(todo)} DOI baru ({len(results)} dari cache)...")
    select_fields = "id,doi,display_name,publication_year,primary_location,authorships,cited_by_count,referenced_works"

    for i in range(0, len(todo), 40):
        batch = todo[i : i + 40]
        filter_str = "|".join(batch)
        data = request_json(
            session,
            OPENALEX_WORKS_URL,
            params={
                "filter": f"doi:{filter_str}",
                "per-page": 50,
                "select": select_fields,
                "mailto": email,
            },
            pause=0.12,
        )
        matched = set()
        if data and data.get("results"):
            for w in data["results"]:
                parsed = parse_openalex_work(w)
                if parsed["doi"]:
                    results[parsed["doi"]] = parsed
                    cache_put(cache_dir, f"oa_doi|{parsed['doi']}", parsed)
                    matched.add(parsed["doi"])
        for d in batch:
            if d not in matched:
                cache_put(cache_dir, f"oa_doi|{d}", {})
    return results


def fetch_openalex_by_ids(
    session: requests.Session,
    oa_ids: list[str],
    email: str,
    cache_dir: Path,
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    unique_ids = sorted({oid.replace("https://openalex.org/", "").strip() for oid in oa_ids if oid})
    todo = []
    for oid in unique_ids:
        cached = cache_get(cache_dir, f"oa_id|{oid}")
        if cached is not None:
            if cached:
                results[oid] = cached
        else:
            todo.append(oid)

    log(f"OpenAlex: menyelesaikan detail {len(todo)} referensi unik ({len(results)} dari cache)...")
    select_fields = "id,doi,display_name,publication_year,primary_location,authorships,cited_by_count"

    for i in range(0, len(todo), 50):
        batch = todo[i : i + 50]
        filter_str = "|".join(batch)
        data = request_json(
            session,
            OPENALEX_WORKS_URL,
            params={
                "filter": f"openalex_id:{filter_str}",
                "per-page": 50,
                "select": select_fields,
                "mailto": email,
            },
            pause=0.12,
        )
        matched = set()
        if data and data.get("results"):
            for w in data["results"]:
                parsed = parse_openalex_work(w)
                oid = parsed["openalex_id"]
                if oid:
                    results[oid] = parsed
                    cache_put(cache_dir, f"oa_id|{oid}", parsed)
                    matched.add(oid)
        for oid in batch:
            if oid not in matched:
                cache_put(cache_dir, f"oa_id|{oid}", {})
        if (i // 50 + 1) % 10 == 0 or i + 50 >= len(todo):
            log(f"  Progres resolusi referensi: {min(i + 50, len(todo))}/{len(todo)}")
    return results


def fetch_openalex_by_title(
    session: requests.Session,
    title: str,
    email: str,
    cache_dir: Path,
) -> dict | None:
    nt = norm_title(title)
    if not nt:
        return None
    cached = cache_get(cache_dir, f"oa_title|{nt}")
    if cached is not None:
        return cached or None

    clean_q = re.sub(r"[^\w\s]", " ", title).strip()
    if len(clean_q) < 10:
        return None
    data = request_json(
        session,
        OPENALEX_WORKS_URL,
        params={
            "search": clean_q[:200],
            "per-page": 3,
            "select": "id,doi,display_name,publication_year,primary_location,authorships,cited_by_count,referenced_works",
            "mailto": email,
        },
        pause=0.15,
    )
    best = None
    if data and data.get("results"):
        for w in data["results"]:
            parsed = parse_openalex_work(w)
            if norm_title(parsed["title"]) == nt:
                best = parsed
                break
    cache_put(cache_dir, f"oa_title|{nt}", best or {})
    return best


def fetch_crossref_refs(session: requests.Session, doi: str, email: str, cache_dir: Path) -> list[dict]:
    doi = norm_doi(doi)
    if not doi:
        return []
    cached = cache_get(cache_dir, f"cr_refs|{doi}")
    if cached is not None:
        return cached
    data = request_json(
        session,
        f"{CROSSREF_URL}/{doi}",
        headers={"User-Agent": f"slr-citation-graph/1.0 (mailto:{email})"},
        pause=0.15,
    )
    if isinstance(data, dict) and data.get("__forbidden__"):
        return [{"__forbidden__": True}]
    refs = []
    if data and isinstance(data.get("message"), dict):
        for ref in data["message"].get("reference") or []:
            r_doi = norm_doi(ref.get("DOI") or "")
            r_title = ref.get("article-title") or ref.get("volume-title") or ref.get("unstructured") or ""
            r_journal = ref.get("journal-title") or ""
            r_year = ref.get("year") or ""
            r_author = ref.get("author") or ""
            if r_doi or r_title:
                refs.append({
                    "doi": r_doi,
                    "title": r_title[:250],
                    "journal": r_journal,
                    "year": str(r_year),
                    "authors": r_author,
                    "cited_by_count": 0,
                })
    cache_put(cache_dir, f"cr_refs|{doi}", refs)
    return refs


def build_and_export(
    csv_path: Path,
    out_dir: Path,
    email: str,
    max_graph_refs: int = 60,
    min_local_cite: int = 2,
) -> None:
    if not csv_path.exists():
        raise FileNotFoundError(f"File tidak ditemukan: {csv_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = out_dir / "cache_referensi"

    df_slr = pd.read_csv(csv_path, dtype=str).fillna("")
    log(f"Membaca {len(df_slr)} paper dari {csv_path}")

    session = requests.Session()
    session.headers["User-Agent"] = f"slr-citation-graph/1.0 (mailto:{email})"

    # 1. Cocokkan paper SLR ke OpenAlex (DOI dulu, lalu judul)
    dois = [norm_doi(d) for d in df_slr["doi"].tolist() if norm_doi(d)]
    oa_by_doi = fetch_openalex_by_dois(session, dois, email, cache_dir)

    slr_papers: list[dict] = []
    slr_node_by_oa: dict[str, str] = {}
    slr_node_by_doi: dict[str, str] = {}
    slr_node_by_title: dict[str, str] = {}

    for idx, row in df_slr.iterrows():
        doi = norm_doi(row.get("doi", ""))
        title = row.get("title", "").strip()
        oa = oa_by_doi.get(doi)
        if not oa and title:
            oa = fetch_openalex_by_title(session, title, email, cache_dir)

        pid = f"SLR_{idx + 1:03d}"
        oa_id = oa["openalex_id"] if oa else ""
        journal = row.get("journal", "").strip() or (oa["journal"] if oa else "")
        year = row.get("year", "").strip() or (oa["year"] if oa else "")
        authors = row.get("authors", "").strip() or (oa["authors"] if oa else "")
        cited_by = oa["cited_by_count"] if oa else 0
        ref_ids = oa["referenced_works"] if oa else []

        paper_info = {
            "paper_id": pid,
            "openalex_id": oa_id,
            "doi": doi or (oa["doi"] if oa else ""),
            "title": title or (oa["title"] if oa else ""),
            "year": year,
            "journal": journal,
            "authors": authors,
            "source_db": row.get("source", ""),
            "global_citations": cited_by,
            "ref_oa_ids": ref_ids,
            "crossref_refs": [],
        }
        slr_papers.append(paper_info)
        if oa_id:
            slr_node_by_oa[oa_id] = pid
        if paper_info["doi"]:
            slr_node_by_doi[paper_info["doi"]] = pid
        if paper_info["title"]:
            slr_node_by_title[norm_title(paper_info["title"])] = pid

    # Fallback Crossref untuk paper ber-DOI yang referensi OpenAlex-nya kosong
    empty_ref_dois = [p for p in slr_papers if not p["ref_oa_ids"] and p["doi"]]
    if empty_ref_dois:
        log(f"Mencoba Crossref untuk {len(empty_ref_dois)} paper tanpa referensi di OpenAlex...")
        for idx_cr, p in enumerate(empty_ref_dois, 1):
            res_cr = fetch_crossref_refs(session, p["doi"], email, cache_dir)
            if res_cr == [{"__forbidden__": True}]:
                log("Crossref tidak dapat diakses; melanjutkan dengan data OpenAlex.")
                break
            p["crossref_refs"] = res_cr
            if idx_cr % 25 == 0 or idx_cr == len(empty_ref_dois):
                log(f"  Progres Crossref: {idx_cr}/{len(empty_ref_dois)}")

    # 2. Resolusi metadata seluruh referensi OpenAlex
    all_ref_oa_ids = [rid for p in slr_papers for rid in p["ref_oa_ids"]]
    oa_refs_meta = fetch_openalex_by_ids(session, all_ref_oa_ids, email, cache_dir)

    # Bangun kamus entitas unik untuk semua node (SLR + Referensi)
    nodes_meta: dict[str, dict] = {}
    for p in slr_papers:
        nodes_meta[p["paper_id"]] = {
            "node_id": p["paper_id"],
            "is_slr": True,
            "openalex_id": p["openalex_id"],
            "doi": p["doi"],
            "title": p["title"],
            "year": p["year"],
            "journal": p["journal"],
            "authors": p["authors"],
            "global_citations": p["global_citations"],
        }

    # Bangun edge sitasi berarah: (source_pid, target_node_id)
    citation_edges: list[dict] = []
    seen_edges: set[tuple[str, str]] = set()
    paper_to_refs: dict[str, list[str]] = defaultdict(list)

    for p in slr_papers:
        src_id = p["paper_id"]

        # Dari OpenAlex
        for rid in p["ref_oa_ids"]:
            rmeta = oa_refs_meta.get(rid)
            if not rmeta:
                continue
            r_doi = rmeta.get("doi", "")
            r_nt = norm_title(rmeta.get("title", ""))

            # Cek apakah referensi ini juga termasuk dalam korpus SLR
            target_id = (
                slr_node_by_oa.get(rid)
                or (slr_node_by_doi.get(r_doi) if r_doi else None)
                or (slr_node_by_title.get(r_nt) if r_nt else None)
            )
            in_slr = target_id is not None
            if not target_id:
                target_id = f"REF_{rid}"
                if target_id not in nodes_meta:
                    nodes_meta[target_id] = {
                        "node_id": target_id,
                        "is_slr": False,
                        "openalex_id": rid,
                        "doi": r_doi,
                        "title": rmeta.get("title", ""),
                        "year": rmeta.get("year", ""),
                        "journal": rmeta.get("journal", ""),
                        "authors": rmeta.get("authors", ""),
                        "global_citations": rmeta.get("cited_by_count", 0),
                    }

            if target_id == src_id or (src_id, target_id) in seen_edges:
                continue
            seen_edges.add((src_id, target_id))
            paper_to_refs[src_id].append(target_id)
            tmeta = nodes_meta[target_id]
            citation_edges.append({
                "source_id": src_id,
                "source_title": p["title"],
                "source_year": p["year"],
                "source_journal": p["journal"],
                "target_id": target_id,
                "target_doi": tmeta["doi"],
                "target_title": tmeta["title"],
                "target_year": tmeta["year"],
                "target_journal": tmeta["journal"],
                "target_authors": tmeta["authors"],
                "target_global_citations": tmeta["global_citations"],
                "in_slr_corpus": in_slr,
                "extract_source": "OpenAlex",
            })

        # Dari Crossref fallback
        for cref in p["crossref_refs"]:
            r_doi = cref["doi"]
            r_nt = norm_title(cref["title"])
            target_id = (
                (slr_node_by_doi.get(r_doi) if r_doi else None)
                or (slr_node_by_title.get(r_nt) if r_nt else None)
            )
            in_slr = target_id is not None
            if not target_id:
                key = r_doi or r_nt
                if not key:
                    continue
                target_id = f"REF_CR_{hashlib.md5(key.encode('utf-8')).hexdigest()[:10]}"
                if target_id not in nodes_meta:
                    nodes_meta[target_id] = {
                        "node_id": target_id,
                        "is_slr": False,
                        "openalex_id": "",
                        "doi": r_doi,
                        "title": cref["title"],
                        "year": cref["year"],
                        "journal": cref["journal"],
                        "authors": cref["authors"],
                        "global_citations": 0,
                    }

            if target_id == src_id or (src_id, target_id) in seen_edges:
                continue
            seen_edges.add((src_id, target_id))
            paper_to_refs[src_id].append(target_id)
            tmeta = nodes_meta[target_id]
            citation_edges.append({
                "source_id": src_id,
                "source_title": p["title"],
                "source_year": p["year"],
                "source_journal": p["journal"],
                "target_id": target_id,
                "target_doi": tmeta["doi"],
                "target_title": tmeta["title"],
                "target_year": tmeta["year"],
                "target_journal": tmeta["journal"],
                "target_authors": tmeta["authors"],
                "target_global_citations": tmeta["global_citations"],
                "in_slr_corpus": in_slr,
                "extract_source": "Crossref",
            })

    log(f"Total relasi referensi terekstrak: {len(citation_edges)} edge dari {len(slr_papers)} paper SLR.")

    # 3. Hitung metrik sitasi lokal & global, graf, dan ko-sitasi
    G_full = nx.DiGraph()
    for nid, nmeta in nodes_meta.items():
        G_full.add_node(
            nid,
            label=short_label(nmeta["title"], nmeta["authors"], nmeta["year"]),
            title=nmeta["title"],
            doi=nmeta["doi"],
            year=nmeta["year"],
            journal=nmeta["journal"],
            authors=nmeta["authors"],
            is_slr=nmeta["is_slr"],
            global_citations=int(nmeta["global_citations"]),
        )
    for edge in citation_edges:
        G_full.add_edge(edge["source_id"], edge["target_id"], in_slr=edge["in_slr_corpus"])

    local_in_deg = dict(G_full.in_degree())
    local_out_deg = dict(G_full.out_degree())
    try:
        pagerank = nx.pagerank(G_full)
    except Exception:
        pagerank = {n: 0.0 for n in G_full.nodes()}

    # Simpan referensi_per_paper.csv
    df_edges = pd.DataFrame(citation_edges)
    df_edges.to_csv(out_dir / "referensi_per_paper.csv", index=False, encoding="utf-8-sig")

    # Simpan ringkasan_paper_slr.csv
    slr_rows = []
    for p in slr_papers:
        nid = p["paper_id"]
        slr_rows.append({
            "paper_id": nid,
            "title": p["title"],
            "authors": p["authors"],
            "year": p["year"],
            "journal": p["journal"],
            "doi": p["doi"],
            "source_db": p["source_db"],
            "jumlah_referensi_terekstrak": local_out_deg.get(nid, 0),
            "sitasi_internal_korpus": local_in_deg.get(nid, 0),
            "sitasi_global_openalex": p["global_citations"],
            "pagerank": round(pagerank.get(nid, 0.0), 6),
        })
    df_slr_summary = pd.DataFrame(slr_rows).sort_values(
        by=["sitasi_global_openalex", "sitasi_internal_korpus"], ascending=False
    )
    df_slr_summary.to_csv(out_dir / "ringkasan_paper_slr.csv", index=False, encoding="utf-8-sig")

    # Simpan top_referensi_tersitasi.csv (semua paper yang minimal disitasi 1x oleh korpus SLR)
    cited_rows = []
    for nid, deg in local_in_deg.items():
        if deg <= 0:
            continue
        m = nodes_meta[nid]
        cited_rows.append({
            "node_id": nid,
            "in_slr_corpus": m["is_slr"],
            "title": m["title"],
            "authors": m["authors"],
            "year": m["year"],
            "journal": m["journal"],
            "doi": m["doi"],
            "sitasi_lokal_korpus": deg,
            "sitasi_global_openalex": m["global_citations"],
            "pagerank": round(pagerank.get(nid, 0.0), 6),
        })
    df_top_refs = pd.DataFrame(cited_rows)
    if not df_top_refs.empty:
        df_top_refs = df_top_refs.sort_values(
            by=["sitasi_lokal_korpus", "sitasi_global_openalex"], ascending=False
        )
    df_top_refs.to_csv(out_dir / "top_referensi_tersitasi.csv", index=False, encoding="utf-8-sig")

    # Agregasi Jurnal Bersitasi Tinggi (gabungan dari referensi yang disitasi + paper SLR)
    journal_stats: dict[str, dict] = defaultdict(lambda: {
        "sitasi_dari_korpus": 0,
        "paper_slr_di_jurnal": 0,
        "paper_referensi_unik": set(),
        "total_sitasi_global_slr": 0,
        "total_sitasi_global_ref": 0,
        "ref_global_seen": set(),
    })

    for p in slr_papers:
        j = (p["journal"] or "").strip()
        if j:
            journal_stats[j]["paper_slr_di_jurnal"] += 1
            journal_stats[j]["total_sitasi_global_slr"] += p["global_citations"]

    for edge in citation_edges:
        j = (edge["target_journal"] or "").strip()
        if not j:
            continue
        tid = edge["target_id"]
        journal_stats[j]["sitasi_dari_korpus"] += 1
        journal_stats[j]["paper_referensi_unik"].add(tid)
        if tid not in journal_stats[j]["ref_global_seen"]:
            journal_stats[j]["ref_global_seen"].add(tid)
            journal_stats[j]["total_sitasi_global_ref"] += int(edge["target_global_citations"] or 0)

    journal_rows = []
    for j, st in journal_stats.items():
        n_ref_unik = len(st["paper_referensi_unik"])
        n_slr = st["paper_slr_di_jurnal"]
        journal_rows.append({
            "journal": j,
            "sitasi_dari_korpus_slr": st["sitasi_dari_korpus"],
            "jumlah_paper_referensi_unik": n_ref_unik,
            "jumlah_paper_slr": n_slr,
            "total_sitasi_global_paper_slr": st["total_sitasi_global_slr"],
            "total_sitasi_global_referensi": st["total_sitasi_global_ref"],
            "rata_sitasi_global_per_slr": round(st["total_sitasi_global_slr"] / n_slr, 1) if n_slr else 0.0,
        })
    df_journals = pd.DataFrame(journal_rows)
    if not df_journals.empty:
        df_journals = df_journals.sort_values(
            by=["sitasi_dari_korpus_slr", "total_sitasi_global_paper_slr", "total_sitasi_global_referensi"],
            ascending=False,
        )
    df_journals.to_csv(out_dir / "top_jurnal_tersitasi.csv", index=False, encoding="utf-8-sig")

    # 4. Hitung Ko-Sitasi Paper & Ko-Sitasi Jurnal
    # Dua paper berko-sitasi jika keduanya muncul pada daftar referensi paper SLR yang sama.
    top_ref_ids = set(
        df_top_refs.head(max_graph_refs)["node_id"].tolist()
        if not df_top_refs.empty
        else []
    )
    paper_cocite_counter: Counter[tuple[str, str]] = Counter()
    journal_cocite_counter: Counter[tuple[str, str]] = Counter()

    for src_id, refs in paper_to_refs.items():
        # Batasi pasangan ke top_ref_ids agar cepat & bermakna
        filtered_refs = sorted(set(r for r in refs if r in top_ref_ids))
        for a, b in itertools.combinations(filtered_refs, 2):
            paper_cocite_counter[(a, b)] += 1

        ref_journals = sorted({
            (nodes_meta[r]["journal"] or "").strip()
            for r in refs
            if (nodes_meta[r]["journal"] or "").strip()
        })
        for ja, jb in itertools.combinations(ref_journals, 2):
            journal_cocite_counter[(ja, jb)] += 1

    cocite_paper_rows = []
    for (a, b), w in paper_cocite_counter.most_common(500):
        ma, mb = nodes_meta[a], nodes_meta[b]
        cocite_paper_rows.append({
            "paper_a_id": a,
            "paper_a_title": ma["title"],
            "paper_a_year": ma["year"],
            "paper_a_journal": ma["journal"],
            "paper_b_id": b,
            "paper_b_title": mb["title"],
            "paper_b_year": mb["year"],
            "paper_b_journal": mb["journal"],
            "co_citation_count": w,
        })
    df_cocite_paper = pd.DataFrame(cocite_paper_rows)
    df_cocite_paper.to_csv(out_dir / "ko_sitasi_paper.csv", index=False, encoding="utf-8-sig")

    cocite_journal_rows = [
        {"journal_a": ja, "journal_b": jb, "co_citation_count": w}
        for (ja, jb), w in journal_cocite_counter.most_common(500)
    ]
    df_cocite_journal = pd.DataFrame(cocite_journal_rows)
    df_cocite_journal.to_csv(out_dir / "ko_sitasi_jurnal.csv", index=False, encoding="utf-8-sig")

    # 5. Ekspor GraphML lengkap (untuk Gephi/Cytoscape)
    nx.write_graphml(G_full, out_dir / "graf_sitasi_paper_lengkap.graphml")

    # 6. Bangun Subgraf Paper-ke-Paper yang Bersih untuk Visualisasi
    # Simpan semua paper SLR yang punya edge + referensi yang disitasi >= min_local_cite (atau top refs)
    hub_refs = {
        nid for nid, deg in local_in_deg.items()
        if (nodes_meta[nid]["is_slr"] and (deg > 0 or local_out_deg.get(nid, 0) > 0))
        or deg >= min_local_cite
    }
    # Jika korpus kecil sehingga hub_refs terlalu sedikit, ambil top 40 referensi
    if sum(1 for n in hub_refs if not nodes_meta[n]["is_slr"]) < 15 and not df_top_refs.empty:
        hub_refs |= set(df_top_refs.head(40)["node_id"].tolist())
    # Batasi maksimal ~120 node referensi agar visualisasi tetap rapi
    non_slr_hubs = [
        nid for nid in (df_top_refs["node_id"].tolist() if not df_top_refs.empty else [])
        if nid in hub_refs and not nodes_meta[nid]["is_slr"]
    ][:max_graph_refs]
    slr_active = [
        p["paper_id"] for p in slr_papers
        if local_in_deg.get(p["paper_id"], 0) > 0 or local_out_deg.get(p["paper_id"], 0) > 0
    ]
    # Jika paper SLR terlalu banyak, pilih top 60 SLR berdasarkan koneksi & sitasi
    if len(slr_active) > 60:
        slr_active = sorted(
            slr_active,
            key=lambda n: (local_in_deg.get(n, 0), nodes_meta[n]["global_citations"], local_out_deg.get(n, 0)),
            reverse=True,
        )[:60]

    keep_nodes = set(slr_active) | set(non_slr_hubs)
    G_vis = G_full.subgraph(keep_nodes).copy()
    # Hapus node terisolasi
    isolated = list(nx.isolates(G_vis))
    G_vis.remove_nodes_from(isolated)
    nx.write_graphml(G_vis, out_dir / "graf_sitasi_paper_inti.graphml")

    # Graf Ko-Sitasi Paper (untuk visualisasi)
    G_cocite_p = nx.Graph()
    for (a, b), w in paper_cocite_counter.most_common(150):
        if w < 2 and len(paper_cocite_counter) > 30:
            continue
        for nid in (a, b):
            if nid not in G_cocite_p:
                m = nodes_meta[nid]
                G_cocite_p.add_node(
                    nid,
                    label=short_label(m["title"], m["authors"], m["year"]),
                    title=m["title"],
                    journal=m["journal"],
                    year=m["year"],
                    local_citations=local_in_deg.get(nid, 0),
                    global_citations=m["global_citations"],
                    is_slr=m["is_slr"],
                )
        G_cocite_p.add_edge(a, b, weight=w)
    nx.write_graphml(G_cocite_p, out_dir / "graf_ko_sitasi_paper.graphml")

    # Graf Ko-Sitasi Jurnal (Top 25 jurnal)
    top_journals = set(df_journals.head(25)["journal"].tolist()) if not df_journals.empty else set()
    G_cocite_j = nx.Graph()
    for (ja, jb), w in journal_cocite_counter.most_common(200):
        if ja in top_journals and jb in top_journals:
            for j in (ja, jb):
                if j not in G_cocite_j:
                    jrow = df_journals[df_journals["journal"] == j].iloc[0]
                    G_cocite_j.add_node(
                        j,
                        label=j,
                        sitasi_korpus=int(jrow["sitasi_dari_korpus_slr"]),
                        sitasi_global_ref=int(jrow["total_sitasi_global_referensi"]),
                    )
            G_cocite_j.add_edge(ja, jb, weight=w)
    nx.write_graphml(G_cocite_j, out_dir / "graf_ko_sitasi_jurnal.graphml")

    # 7. Render Gambar Statis PNG (Matplotlib)
    plot_citation_png(G_vis, nodes_meta, local_in_deg, out_dir / "graf_sitasi_paper.png")
    plot_top_journals_png(df_journals, df_top_refs, out_dir / "top_jurnal_dan_paper_tersitasi.png")
    plot_cocite_journal_png(G_cocite_j, out_dir / "graf_ko_sitasi_jurnal.png")

    # 8. Buat Dashboard Ringkasan HTML Terpadu (Satu File)
    write_dashboard_html(
        out_dir=out_dir,
        slr_papers=slr_papers,
        citation_edges=citation_edges,
        nodes_meta=nodes_meta,
        local_in_deg=local_in_deg,
        local_out_deg=local_out_deg,
        paper_cocite_counter=paper_cocite_counter,
        journal_cocite_counter=journal_cocite_counter,
        df_slr_summary=df_slr_summary,
        df_top_refs=df_top_refs,
        df_journals=df_journals,
        df_cocite_paper=df_cocite_paper,
        df_cocite_journal=df_cocite_journal,
    )

    log("SELESAI! Semua hasil ekstraksi referensi, peringkat sitasi, dan graf tersimpan di: " + str(out_dir.resolve()))


def render_pyvis_citation(G: nx.DiGraph, nodes_meta: dict, local_in_deg: dict, out_html: Path) -> None:
    net = Network(height="780px", width="100%", directed=True, bgcolor="#0f172a", font_color="#e2e8f0")
    net.barnes_hut(gravity=-18000, central_gravity=0.35, spring_length=140, spring_strength=0.04)

    for nid in G.nodes():
        m = nodes_meta[nid]
        loc = local_in_deg.get(nid, 0)
        glob = m["global_citations"]
        is_slr = m["is_slr"]
        color = "#38bdf8" if is_slr else ("#f59e0b" if loc >= 3 else "#94a3b8")
        size = max(12, min(48, 12 + loc * 4 + (4 if is_slr else 0)))
        tooltip = (
            f"<b>{m['title']}</b><br>"
            f"Tipe: {'Paper SLR' if is_slr else 'Referensi Terekstrak'}<br>"
            f"Penulis: {m['authors']}<br>"
            f"Jurnal: {m['journal']} ({m['year']})<br>"
            f"DOI: {m['doi']}<br>"
            f"Sitasi dalam korpus: {loc} | Sitasi global: {glob}"
        )
        net.add_node(
            nid,
            label=short_label(m["title"], m["authors"], m["year"], max_title=28),
            title=tooltip,
            color=color,
            size=size,
            shape="dot" if not is_slr else "diamond",
        )

    for u, v, d in G.edges(data=True):
        is_internal = bool(d.get("in_slr"))
        net.add_edge(
            u,
            v,
            color="#22c55e" if is_internal else "rgba(148,163,184,0.35)",
            width=2.5 if is_internal else 1.0,
        )

    net.save_graph(str(out_html))


def render_pyvis_cocite(G: nx.Graph, out_html: Path, title_text: str) -> None:
    net = Network(height="760px", width="100%", directed=False, bgcolor="#0f172a", font_color="#e2e8f0")
    net.barnes_hut(gravity=-15000, central_gravity=0.35, spring_length=130)

    for nid, attrs in G.nodes(data=True):
        loc = int(attrs.get("local_citations", 0))
        glob = int(attrs.get("global_citations", 0))
        is_slr = bool(attrs.get("is_slr"))
        color = "#38bdf8" if is_slr else ("#f59e0b" if loc >= 3 else "#a78bfa")
        size = max(12, min(46, 12 + loc * 4))
        tooltip = (
            f"<b>{attrs.get('title', nid)}</b><br>"
            f"Jurnal: {attrs.get('journal', '')} ({attrs.get('year', '')})<br>"
            f"Sitasi lokal: {loc} | Sitasi global: {glob}"
        )
        net.add_node(nid, label=attrs.get("label", nid), title=tooltip, color=color, size=size)

    for u, v, d in G.edges(data=True):
        w = int(d.get("weight", 1))
        net.add_edge(u, v, value=w, title=f"Ko-sitasi: {w}x", color="rgba(248,250,252,0.4)")

    net.save_graph(str(out_html))


def render_pyvis_journal(G: nx.Graph, out_html: Path, title_text: str) -> None:
    net = Network(height="740px", width="100%", directed=False, bgcolor="#0f172a", font_color="#e2e8f0")
    net.barnes_hut(gravity=-14000, central_gravity=0.4, spring_length=150)

    for j, attrs in G.nodes(data=True):
        cit = int(attrs.get("sitasi_korpus", 1))
        glob = int(attrs.get("sitasi_global_ref", 0))
        size = max(14, min(52, 12 + cit * 1.2))
        tooltip = (
            f"<b>{j}</b><br>"
            f"Sitasi dari korpus SLR: {cit}<br>"
            f"Total sitasi global referensi: {glob:,}"
        )
        net.add_node(j, label=j[:36], title=tooltip, color="#34d399", size=size)

    for u, v, d in G.edges(data=True):
        w = int(d.get("weight", 1))
        net.add_edge(u, v, value=w, title=f"Ko-sitasi jurnal: {w}x", color="rgba(148,163,184,0.45)")

    net.save_graph(str(out_html))


def plot_citation_png(G: nx.DiGraph, nodes_meta: dict, local_in_deg: dict, out_png: Path) -> None:
    fig, ax = plt.subplots(figsize=(14, 10), dpi=180)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")

    if G.number_of_nodes() == 0:
        ax.text(0.5, 0.5, "Belum ada relasi sitasi untuk digambarkan", color="white", ha="center", va="center")
        ax.axis("off")
        fig.savefig(out_png, bbox_inches="tight")
        plt.close(fig)
        return

    pos = nx.spring_layout(G, k=0.9, iterations=80, seed=42)
    slr_nodes = [n for n in G.nodes() if nodes_meta[n]["is_slr"]]
    ref_nodes = [n for n in G.nodes() if not nodes_meta[n]["is_slr"]]

    internal_edges = [(u, v) for u, v, d in G.edges(data=True) if d.get("in_slr")]
    ext_edges = [(u, v) for u, v, d in G.edges(data=True) if not d.get("in_slr")]

    nx.draw_networkx_edges(
        G, pos, edgelist=ext_edges, ax=ax,
        edge_color="#64748b", alpha=0.35, arrows=True, arrowsize=10, width=0.8
    )
    if internal_edges:
        nx.draw_networkx_edges(
            G, pos, edgelist=internal_edges, ax=ax,
            edge_color="#22c55e", alpha=0.85, arrows=True, arrowsize=14, width=1.8
        )

    nx.draw_networkx_nodes(
        G, pos, nodelist=ref_nodes, ax=ax,
        node_color="#f59e0b",
        node_size=[max(80, min(900, 70 + local_in_deg.get(n, 0) * 65)) for n in ref_nodes],
        alpha=0.9, label="Referensi Kunci"
    )
    nx.draw_networkx_nodes(
        G, pos, nodelist=slr_nodes, ax=ax,
        node_color="#38bdf8", node_shape="D",
        node_size=[max(100, min(700, 100 + local_in_deg.get(n, 0) * 65)) for n in slr_nodes],
        alpha=0.95, label="Paper SLR"
    )

    # Beri label hanya untuk node paling penting agar tidak bertumpuk
    top_label_nodes = sorted(
        G.nodes(),
        key=lambda n: (local_in_deg.get(n, 0), nodes_meta[n]["global_citations"]),
        reverse=True,
    )[:25]
    labels = {
        n: short_label(nodes_meta[n]["title"], nodes_meta[n]["authors"], nodes_meta[n]["year"], max_title=22)
        for n in top_label_nodes
    }
    nx.draw_networkx_labels(G, pos, labels=labels, ax=ax, font_size=7.5, font_color="#f8fafc")

    ax.set_title("Graf Sitasi Paper-ke-Paper (Biru = Paper SLR, Oranye = Referensi Kunci, Hijau = Sitasi Internal)",
                 color="#f8fafc", fontsize=12, fontweight="bold", pad=14)
    ax.legend(facecolor="#1e293b", edgecolor="#334155", labelcolor="#f8fafc", loc="upper left")
    ax.axis("off")
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def plot_top_journals_png(df_journals: pd.DataFrame, df_top_refs: pd.DataFrame, out_png: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(15, 7), dpi=180)
    fig.patch.set_facecolor("#ffffff")

    ax1, ax2 = axes
    if not df_journals.empty:
        top_j = df_journals.head(15).iloc[::-1]
        labels_j = [j[:42] + ("..." if len(j) > 42 else "") for j in top_j["journal"]]
        ax1.barh(labels_j, top_j["sitasi_dari_korpus_slr"], color="#0ea5e9")
        ax1.set_title("Top 15 Jurnal Berdasarkan Sitasi dari Korpus SLR", fontsize=11, fontweight="bold")
        ax1.set_xlabel("Jumlah Sitasi Masuk dari Paper SLR")
        ax1.grid(axis="x", linestyle="--", alpha=0.4)
    else:
        ax1.text(0.5, 0.5, "Tidak ada data jurnal", ha="center", va="center")

    if not df_top_refs.empty:
        top_r = df_top_refs.head(15).iloc[::-1]
        labels_r = [
            short_label(r["title"], r["authors"], r["year"], max_title=36)
            for _, r in top_r.iterrows()
        ]
        ax2.barh(labels_r, top_r["sitasi_lokal_korpus"], color="#f59e0b")
        ax2.set_title("Top 15 Paper Referensi Paling Banyak Disitasi", fontsize=11, fontweight="bold")
        ax2.set_xlabel("Jumlah Paper SLR yang Mensitasi")
        ax2.grid(axis="x", linestyle="--", alpha=0.4)
    else:
        ax2.text(0.5, 0.5, "Tidak ada data referensi", ha="center", va="center")

    plt.tight_layout()
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def plot_cocite_journal_png(G: nx.Graph, out_png: Path) -> None:
    fig, ax = plt.subplots(figsize=(13, 9), dpi=180)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")

    if G.number_of_nodes() == 0:
        ax.text(0.5, 0.5, "Belum ada relasi ko-sitasi jurnal", color="white", ha="center", va="center")
        ax.axis("off")
        fig.savefig(out_png, bbox_inches="tight")
        plt.close(fig)
        return

    pos = nx.spring_layout(G, k=1.1, iterations=80, seed=42)
    weights = [d.get("weight", 1) for _, _, d in G.edges(data=True)]
    max_w = max(weights) if weights else 1
    nx.draw_networkx_edges(
        G, pos, ax=ax,
        width=[0.6 + 3.5 * (w / max_w) for w in weights],
        edge_color="#94a3b8", alpha=0.45
    )
    sizes = [max(160, min(1400, 120 + G.nodes[n].get("sitasi_korpus", 1) * 18)) for n in G.nodes()]
    nx.draw_networkx_nodes(G, pos, ax=ax, node_color="#10b981", node_size=sizes, alpha=0.92)
    labels = {n: n[:30] + ("..." if len(n) > 30 else "") for n in G.nodes()}
    nx.draw_networkx_labels(G, pos, labels=labels, ax=ax, font_size=8, font_color="#f8fafc")

    ax.set_title("Graf Ko-Sitasi Jurnal (Top 25 Jurnal)", color="#f8fafc", fontsize=12, fontweight="bold", pad=12)
    ax.axis("off")
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def df_to_html_table(df: pd.DataFrame, cols: list[str], limit: int = 20) -> str:
    if df.empty:
        return "<p><em>Tidak ada data.</em></p>"
    sub = df[cols].head(limit)
    return sub.to_html(index=False, classes="tbl", border=0, escape=True)


def write_dashboard_html(
    *,
    out_dir: Path,
    slr_papers: list[dict],
    citation_edges: list[dict],
    nodes_meta: dict[str, dict],
    local_in_deg: dict[str, int],
    local_out_deg: dict[str, int],
    paper_cocite_counter: Counter[tuple[str, str]],
    journal_cocite_counter: Counter[tuple[str, str]],
    df_slr_summary: pd.DataFrame,
    df_top_refs: pd.DataFrame,
    df_journals: pd.DataFrame,
    df_cocite_paper: pd.DataFrame,
    df_cocite_journal: pd.DataFrame,
) -> None:
    internal_cnt = sum(1 for e in citation_edges if e["in_slr_corpus"])

    # --- Siapkan payload JSON untuk 3 graf interaktif ---
    # 1. Graf Sitasi Paper-ke-Paper: seluruh paper SLR aktif + top 160 referensi yang disitasi
    top_ref_160 = set(df_top_refs.head(160)["node_id"].tolist()) if not df_top_refs.empty else set()
    slr_ids = {p["paper_id"] for p in slr_papers}
    cit_keep = slr_ids | top_ref_160
    cit_nodes = []
    for nid in cit_keep:
        m = nodes_meta[nid]
        loc = int(local_in_deg.get(nid, 0))
        out_d = int(local_out_deg.get(nid, 0))
        if not m["is_slr"] and loc == 0:
            continue
        if m["is_slr"] and loc == 0 and out_d == 0:
            continue
        cit_nodes.append({
            "id": nid,
            "label": short_label(m["title"], m["authors"], m["year"], max_title=28),
            "title": m["title"],
            "authors": m["authors"],
            "year": m["year"],
            "journal": m["journal"],
            "doi": m["doi"],
            "is_slr": bool(m["is_slr"]),
            "loc": loc,
            "glob": int(m["global_citations"]),
        })
    cit_node_ids = {n["id"] for n in cit_nodes}
    cit_edges = [
        {
            "from": e["source_id"],
            "to": e["target_id"],
            "in_slr": bool(e["in_slr_corpus"]),
        }
        for e in citation_edges
        if e["source_id"] in cit_node_ids and e["target_id"] in cit_node_ids
    ]

    # 2. Graf Ko-Sitasi Paper (semua pasangan w >= 1 di antara top referensi, hingga 1200 edge teratas)
    pc_edges = []
    pc_node_ids = set()
    for (a, b), w in paper_cocite_counter.most_common(1200):
        pc_edges.append({"from": a, "to": b, "w": int(w)})
        pc_node_ids.add(a)
        pc_node_ids.add(b)
    pc_nodes = []
    for nid in pc_node_ids:
        m = nodes_meta[nid]
        pc_nodes.append({
            "id": nid,
            "label": short_label(m["title"], m["authors"], m["year"], max_title=28),
            "title": m["title"],
            "authors": m["authors"],
            "year": m["year"],
            "journal": m["journal"],
            "doi": m["doi"],
            "is_slr": bool(m["is_slr"]),
            "loc": int(local_in_deg.get(nid, 0)),
            "glob": int(m["global_citations"]),
        })

    # 3. Graf Ko-Sitasi Jurnal (top 40 jurnal + semua pasangan w >= 1 di antara mereka)
    top_40_journals = df_journals.head(40)["journal"].tolist() if not df_journals.empty else []
    top_40_set = set(top_40_journals)
    j_rank_map = {j: idx + 1 for idx, j in enumerate(top_40_journals)}
    jc_edges = []
    for (ja, jb), w in journal_cocite_counter.items():
        if ja in top_40_set and jb in top_40_set:
            jc_edges.append({"from": ja, "to": jb, "w": int(w)})
    jc_edges.sort(key=lambda x: x["w"], reverse=True)

    jc_nodes = []
    if not df_journals.empty:
        for _, row in df_journals.head(40).iterrows():
            jname = row["journal"]
            jc_nodes.append({
                "id": jname,
                "label": jname[:34] + ("..." if len(jname) > 34 else ""),
                "full_name": jname,
                "rank": j_rank_map.get(jname, 99),
                "cit_korpus": int(row["sitasi_dari_korpus_slr"]),
                "ref_unik": int(row["jumlah_paper_referensi_unik"]),
                "slr_cnt": int(row["jumlah_paper_slr"]),
                "glob_slr": int(row["total_sitasi_global_paper_slr"]),
                "glob_ref": int(row["total_sitasi_global_referensi"]),
            })

    # Data tabel untuk JS (top 100 per tabel agar cepat dan ringan)
    journals_tbl = df_journals.head(100).to_dict(orient="records") if not df_journals.empty else []
    refs_tbl = df_top_refs.head(100).to_dict(orient="records") if not df_top_refs.empty else []
    slr_tbl = df_slr_summary.to_dict(orient="records") if not df_slr_summary.empty else []

    payload = {
        "citGraph": {"nodes": cit_nodes, "edges": cit_edges},
        "paperCocite": {"nodes": pc_nodes, "edges": pc_edges},
        "journalCocite": {"nodes": jc_nodes, "edges": jc_edges},
        "tables": {
            "journals": journals_tbl,
            "refs": refs_tbl,
            "slr": slr_tbl,
        },
    }
    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    max_cit_loc = max([n["loc"] for n in cit_nodes if not n["is_slr"]], default=5)
    max_pc_w = max([e["w"] for e in pc_edges], default=5)
    max_jc_w = max([e["w"] for e in jc_edges], default=5)

    html = f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dashboard Terpadu Graf Sitasi &amp; Ko-Sitasi SLR</title>
<style>
  :root {{
    --bg: #0b1120;
    --panel: #111827;
    --card: #1e293b;
    --border: #334155;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --amber: #f59e0b;
    --emerald: #10b981;
    --violet: #a78bfa;
  }}
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    margin: 0;
    line-height: 1.5;
  }}
  .topbar {{
    position: sticky;
    top: 0;
    z-index: 100;
    background: rgba(11, 17, 32, 0.94);
    backdrop-filter: blur(8px);
    border-bottom: 1px solid var(--border);
    padding: 12px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .topbar h1 {{
    margin: 0;
    font-size: 18px;
    color: #f8fafc;
  }}
  .nav-links {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .nav-links a {{
    color: var(--text);
    text-decoration: none;
    font-size: 13px;
    font-weight: 600;
    padding: 6px 12px;
    border-radius: 7px;
    background: var(--card);
    border: 1px solid var(--border);
  }}
  .nav-links a:hover {{
    background: #0284c7;
    border-color: #0284c7;
    color: #fff;
  }}
  .container {{
    max-width: 1440px;
    margin: 0 auto;
    padding: 24px;
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 14px;
    margin-bottom: 26px;
  }}
  .kpi-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
  }}
  .kpi-val {{
    font-size: 30px;
    font-weight: 800;
    color: var(--accent);
  }}
  .kpi-lbl {{
    font-size: 13px;
    color: var(--muted);
    margin-top: 4px;
  }}
  .section {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 20px;
    margin-bottom: 26px;
  }}
  .section-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
  }}
  .section-head h2 {{
    margin: 0;
    font-size: 19px;
    color: #f8fafc;
  }}
  .subtitle {{
    font-size: 13px;
    color: var(--muted);
    margin: 4px 0 0;
  }}
  .controls {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 14px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 14px;
  }}
  .ctrl-group {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .ctrl-group label {{
    font-size: 13px;
    font-weight: 600;
    color: #cbd5e1;
  }}
  input[type="range"] {{
    accent-color: var(--accent);
    cursor: pointer;
  }}
  input[type="number"], input[type="text"], select {{
    background: #0f172a;
    color: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 6px 10px;
    font-size: 13px;
  }}
  input[type="number"] {{ width: 68px; text-align: center; }}
  input[type="text"] {{ width: 240px; }}
  .btn-group {{
    display: flex;
    gap: 5px;
    flex-wrap: wrap;
  }}
  .preset-btn {{
    background: #0f172a;
    color: #cbd5e1;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
  }}
  .preset-btn:hover, .preset-btn.active {{
    background: #0284c7;
    border-color: #38bdf8;
    color: #fff;
  }}
  .stats-pill {{
    margin-left: auto;
    font-size: 12px;
    font-weight: 600;
    color: #e0f2fe;
    background: #0c4a6e;
    border: 1px solid #0284c7;
    padding: 5px 12px;
    border-radius: 999px;
  }}
  .graph-box {{
    width: 100%;
    height: 620px;
    background: #090f1d;
    border: 1px solid var(--border);
    border-radius: 10px;
    position: relative;
    overflow: hidden;
  }}
  .graph-box canvas {{
    display: block;
    width: 100%;
    height: 100%;
    cursor: grab;
  }}
  .graph-box canvas:active {{ cursor: grabbing; }}
  .graph-tools {{
    position: absolute;
    top: 10px;
    right: 10px;
    display: flex;
    gap: 6px;
    z-index: 5;
  }}
  .graph-tools button {{
    background: rgba(30, 41, 59, 0.92);
    color: #f8fafc;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
  }}
  .graph-tools button:hover {{
    background: #0284c7;
    border-color: #38bdf8;
  }}
  .graph-tooltip {{
    position: absolute;
    pointer-events: none;
    display: none;
    max-width: 340px;
    background: rgba(15, 23, 42, 0.96);
    color: #f1f5f9;
    border: 1px solid #38bdf8;
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 12px;
    line-height: 1.45;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.55);
    z-index: 10;
  }}
  .legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 12px;
    color: var(--muted);
    margin-top: 10px;
  }}
  .dot {{
    display: inline-block;
    width: 11px;
    height: 11px;
    border-radius: 50%;
    margin-right: 5px;
    vertical-align: middle;
  }}
  .bar-list {{
    display: grid;
    gap: 8px;
    margin: 12px 0 20px;
  }}
  .bar-row {{
    display: grid;
    grid-template-columns: 280px 1fr 78px;
    align-items: center;
    gap: 12px;
    font-size: 13px;
  }}
  .bar-label {{
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: #f1f5f9;
  }}
  .bar-track {{
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    height: 20px;
    overflow: hidden;
  }}
  .bar-fill {{
    height: 100%;
    background: linear-gradient(90deg, #0284c7, #38bdf8);
    border-radius: 5px;
  }}
  .bar-val {{
    text-align: right;
    font-weight: 700;
    color: var(--accent);
  }}
  .tbl-wrap {{
    max-height: 400px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 10px;
    margin-top: 12px;
  }}
  table.tbl {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    background: var(--card);
  }}
  table.tbl th, table.tbl td {{
    padding: 9px 11px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: top;
  }}
  table.tbl th {{
    position: sticky;
    top: 0;
    background: #0f172a;
    color: var(--accent);
    z-index: 2;
  }}
  table.tbl tr:hover td {{ background: rgba(56, 189, 248, 0.08); }}
  .badge {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
  }}
  .badge-slr {{ background: #0c4a6e; color: #7dd3fc; }}
  .badge-ref {{ background: #451a03; color: #fcd34d; }}
  @media (max-width: 780px) {{
    .bar-row {{ grid-template-columns: 140px 1fr 56px; }}
  }}
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <h1>Dashboard Terpadu SLR: Top Jurnal, Graf Sitasi &amp; Ko-Sitasi</h1>
    </div>
    <div class="nav-links">
      <a href="#sec-top-jurnal">Top Jurnal</a>
      <a href="#sec-graf-sitasi">Graf Sitasi Paper</a>
      <a href="#sec-graf-kositasi-paper">Graf Ko-Sitasi Paper</a>
      <a href="#sec-graf-kositasi-jurnal">Graf Ko-Sitasi Jurnal</a>
      <a href="#sec-tabel-paper">Tabel Paper</a>
    </div>
  </div>

  <div class="container">
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-val">{len(slr_papers)}</div><div class="lbl">Total Paper SLR</div></div>
      <div class="kpi-card"><div class="kpi-val">{len(citation_edges):,}</div><div class="lbl">Total Referensi Terekstrak</div></div>
      <div class="kpi-card"><div class="kpi-val">{internal_cnt}</div><div class="lbl">Sitasi Internal Antar-Paper SLR</div></div>
      <div class="kpi-card"><div class="kpi-val">{len(df_journals):,}</div><div class="lbl">Total Jurnal Tersitasi</div></div>
    </div>

    <!-- 1. TOP JURNAL -->
    <div class="section" id="sec-top-jurnal">
      <div class="section-head">
        <div>
          <h2>1. Top Jurnal dengan Sitasi Tinggi</h2>
          <p class="subtitle">Peringkat jurnal berdasarkan sitasi masuk dari korpus SLR, jumlah paper referensi unik, dan sitasi global.</p>
        </div>
        <div class="ctrl-group">
          <label for="journal-metric">Metrik Grafik:</label>
          <select id="journal-metric">
            <option value="sitasi_dari_korpus_slr">Sitasi dari Korpus SLR</option>
            <option value="jumlah_paper_referensi_unik">Jumlah Paper Referensi Unik</option>
            <option value="total_sitasi_global_referensi">Total Sitasi Global Referensi</option>
            <option value="total_sitasi_global_paper_slr">Total Sitasi Global Paper SLR</option>
          </select>
          <input type="text" id="search-journal" placeholder="Cari nama jurnal...">
        </div>
      </div>
      <div id="journal-bars" class="bar-list"></div>
      <div class="tbl-wrap">
        <table class="tbl" id="tbl-journals">
          <thead>
            <tr>
              <th>#</th>
              <th>Nama Jurnal</th>
              <th>Sitasi dari Korpus SLR</th>
              <th>Paper Referensi Unik</th>
              <th>Paper SLR</th>
              <th>Sitasi Global SLR</th>
              <th>Sitasi Global Referensi</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <!-- 2. GRAF SITASI PAPER KE PAPER -->
    <div class="section" id="sec-graf-sitasi">
      <div class="section-head">
        <div>
          <h2>2. Graf Sitasi Paper-ke-Paper (Paper SLR &rarr; Paper Referensi)</h2>
          <p class="subtitle">Menunjukkan paper mana mensitasi paper mana, termasuk sitasi internal antar-paper SLR (panah hijau).</p>
        </div>
      </div>
      <div class="controls">
        <div class="ctrl-group">
          <label for="cit-min-input">Minimal Sitasi Referensi:</label>
          <input type="range" id="cit-min-range" min="1" max="{max(2, max_cit_loc)}" value="2">
          <input type="number" id="cit-min-input" min="1" max="{max(2, max_cit_loc)}" value="2">
          <div class="btn-group" id="cit-presets"></div>
        </div>
        <div class="ctrl-group">
          <label><input type="checkbox" id="cit-only-internal"> Hanya Sitasi Internal Antar-Paper SLR</label>
        </div>
        <div class="ctrl-group">
          <input type="text" id="cit-search" placeholder="Cari judul/penulis di graf...">
        </div>
        <div class="stats-pill" id="cit-stats">Node: 0 | Edge: 0</div>
      </div>
      <div id="net-citation" class="graph-box"></div>
      <div class="legend">
        <span><span class="dot" style="background:#38bdf8;border-radius:2px;"></span>Paper SLR (Kotak/Diamond)</span>
        <span><span class="dot" style="background:#f59e0b;"></span>Referensi Kunci (&ge; 3 sitasi)</span>
        <span><span class="dot" style="background:#94a3b8;"></span>Referensi Lainnya</span>
        <span><span class="dot" style="background:#22c55e;"></span>Panah Hijau = Sitasi Internal Antar-Paper SLR</span>
      </div>
    </div>

    <!-- 3. GRAF KO-SITASI PAPER -->
    <div class="section" id="sec-graf-kositasi-paper">
      <div class="section-head">
        <div>
          <h2>3. Graf Ko-Sitasi Paper</h2>
          <p class="subtitle">Dua paper terhubung jika sering disitasi bersamaan oleh paper SLR. Atur batas minimal ko-sitasi: 1, 2, 3, dan seterusnya.</p>
        </div>
      </div>
      <div class="controls">
        <div class="ctrl-group">
          <label for="pc-min-input">Minimal Ko-Sitasi Paper:</label>
          <input type="range" id="pc-min-range" min="1" max="{max(2, max_pc_w)}" value="{min(2, max_pc_w)}">
          <input type="number" id="pc-min-input" min="1" max="{max(2, max_pc_w)}" value="{min(2, max_pc_w)}">
          <div class="btn-group" id="pc-presets"></div>
        </div>
        <div class="ctrl-group">
          <input type="text" id="pc-search" placeholder="Cari paper di pasangan ko-sitasi...">
        </div>
        <div class="stats-pill" id="pc-stats">Node: 0 | Pasangan: 0</div>
      </div>
      <div id="net-paper-cocite" class="graph-box"></div>
      <div class="legend">
        <span><span class="dot" style="background:#38bdf8;"></span>Paper SLR</span>
        <span><span class="dot" style="background:#f59e0b;"></span>Referensi Kunci (&ge; 3 sitasi)</span>
        <span><span class="dot" style="background:#a78bfa;"></span>Referensi Terko-sitasi</span>
        <span>Tebal garis = frekuensi ko-sitasi</span>
      </div>
      <div class="tbl-wrap">
        <table class="tbl" id="tbl-pc">
          <thead>
            <tr>
              <th>#</th>
              <th>Paper A</th>
              <th>Paper B</th>
              <th>Jumlah Ko-Sitasi</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <!-- 4. GRAF KO-SITASI JURNAL -->
    <div class="section" id="sec-graf-kositasi-jurnal">
      <div class="section-head">
        <div>
          <h2>4. Graf Ko-Sitasi Jurnal</h2>
          <p class="subtitle">Menunjukkan jurnal mana yang paling sering dirujuk bersamaan. Atur batas minimal ko-sitasi: 1, 2, 3, dan seterusnya.</p>
        </div>
      </div>
      <div class="controls">
        <div class="ctrl-group">
          <label for="jc-min-input">Minimal Ko-Sitasi Jurnal:</label>
          <input type="range" id="jc-min-range" min="1" max="{max(2, max_jc_w)}" value="{min(5, max_jc_w)}">
          <input type="number" id="jc-min-input" min="1" max="{max(2, max_jc_w)}" value="{min(5, max_jc_w)}">
          <div class="btn-group" id="jc-presets"></div>
        </div>
        <div class="ctrl-group">
          <label for="jc-topn">Tampilkan Top Jurnal:</label>
          <select id="jc-topn">
            <option value="15">Top 15</option>
            <option value="25" selected>Top 25</option>
            <option value="40">Top 40</option>
          </select>
        </div>
        <div class="stats-pill" id="jc-stats">Jurnal: 0 | Pasangan: 0</div>
      </div>
      <div id="net-journal-cocite" class="graph-box"></div>
      <div class="tbl-wrap">
        <table class="tbl" id="tbl-jc">
          <thead>
            <tr>
              <th>#</th>
              <th>Jurnal A</th>
              <th>Jurnal B</th>
              <th>Jumlah Ko-Sitasi</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <!-- 5. TABEL PAPER REFERENSI & PAPER SLR -->
    <div class="section" id="sec-tabel-paper">
      <div class="section-head">
        <div>
          <h2>5. Daftar Top Paper Referensi &amp; Paper SLR</h2>
          <p class="subtitle">Peringkat paper paling berpengaruh di korpus (sitasi lokal) dan sitasi global OpenAlex.</p>
        </div>
        <div class="ctrl-group">
          <input type="text" id="search-paper" placeholder="Cari judul, penulis, atau jurnal...">
        </div>
      </div>
      <h3>Top Paper Referensi Paling Banyak Disitasi oleh Korpus SLR</h3>
      <div class="tbl-wrap">
        <table class="tbl" id="tbl-refs">
          <thead>
            <tr>
              <th>#</th>
              <th>Judul</th>
              <th>Penulis</th>
              <th>Tahun</th>
              <th>Jurnal</th>
              <th>Sitasi Lokal</th>
              <th>Sitasi Global</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
      <h3 style="margin-top:24px;">Daftar Paper SLR (Diurutkan Sitasi Global)</h3>
      <div class="tbl-wrap">
        <table class="tbl" id="tbl-slr">
          <thead>
            <tr>
              <th>ID</th>
              <th>Judul</th>
              <th>Tahun</th>
              <th>Jurnal</th>
              <th>Referensi</th>
              <th>Sitasi Internal</th>
              <th>Sitasi Global</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </div>

<script>
const DATA = {payload_json};

function esc(s) {{
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}}

function makePresets(containerId, values, onPick) {{
  const el = document.getElementById(containerId);
  el.innerHTML = "";
  values.forEach(v => {{
    const b = document.createElement("button");
    b.className = "preset-btn";
    b.textContent = v;
    b.dataset.val = v;
    b.onclick = () => onPick(v);
    el.appendChild(b);
  }});
}}

function markPreset(containerId, val) {{
  document.querySelectorAll(`#${{containerId}} .preset-btn`).forEach(b => {{
    b.classList.toggle("active", Number(b.dataset.val) === Number(val));
  }});
}}

// --- 1. TOP JURNAL ---
function renderJournals() {{
  const metric = document.getElementById("journal-metric").value;
  const q = document.getElementById("search-journal").value.trim().toLowerCase();
  const rows = DATA.tables.journals
    .filter(r => !q || String(r.journal).toLowerCase().includes(q))
    .slice()
    .sort((a, b) => (Number(b[metric] || 0) - Number(a[metric] || 0)));

  const topBars = rows.slice(0, 12);
  const maxVal = Math.max(1, ...topBars.map(r => Number(r[metric] || 0)));
  document.getElementById("journal-bars").innerHTML = topBars.map(r => {{
    const val = Number(r[metric] || 0);
    const pct = Math.max(2, (val / maxVal) * 100);
    return `<div class="bar-row">
      <div class="bar-label" title="${{esc(r.journal)}}">${{esc(r.journal)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{pct.toFixed(1)}}%"></div></div>
      <div class="bar-val">${{val.toLocaleString("id-ID")}}</div>
    </div>`;
  }}).join("");

  document.querySelector("#tbl-journals tbody").innerHTML = rows.slice(0, 60).map((r, i) => `
    <tr>
      <td>${{i + 1}}</td>
      <td><b>${{esc(r.journal)}}</b></td>
      <td>${{Number(r.sitasi_dari_korpus_slr || 0).toLocaleString("id-ID")}}</td>
      <td>${{Number(r.jumlah_paper_referensi_unik || 0).toLocaleString("id-ID")}}</td>
      <td>${{Number(r.jumlah_paper_slr || 0).toLocaleString("id-ID")}}</td>
      <td>${{Number(r.total_sitasi_global_paper_slr || 0).toLocaleString("id-ID")}}</td>
      <td>${{Number(r.total_sitasi_global_referensi || 0).toLocaleString("id-ID")}}</td>
    </tr>
  `).join("");
}}

// --- ENGINE GRAF INTERAKTIF (PURE HTML5 CANVAS, TANPA CDN) ---
class InteractiveGraph {{
  constructor(containerId, nodes, edges, opts = {{}}) {{
    this.container = document.getElementById(containerId);
    this.directed = Boolean(opts.directed);
    this.nodes = nodes.map(n => ({{ ...n }}));
    this.edges = edges.map(e => ({{ ...e }}));
    this.nodeMap = new Map(this.nodes.map(n => [n.id, n]));
    this.adj = new Map();
    this.nodes.forEach(n => this.adj.set(n.id, new Set()));
    this.edges.forEach(e => {{
      if (this.adj.has(e.from) && this.adj.has(e.to)) {{
        this.adj.get(e.from).add(e.to);
        this.adj.get(e.to).add(e.from);
      }}
    }});

    this.container.innerHTML = "";
    this.canvas = document.createElement("canvas");
    this.tooltip = document.createElement("div");
    this.tooltip.className = "graph-tooltip";
    const tools = document.createElement("div");
    tools.className = "graph-tools";
    tools.innerHTML = `<button type="button" data-act="in">+</button><button type="button" data-act="out">-</button><button type="button" data-act="fit">Reset</button>`;
    this.container.appendChild(this.canvas);
    this.container.appendChild(tools);
    this.container.appendChild(this.tooltip);

    this.ctx = this.canvas.getContext("2d");
    this.scale = 1;
    this.tx = 0;
    this.ty = 0;
    this.hoverNode = null;
    this.hoverEdge = null;
    this.dragNode = null;
    this.panning = false;
    this.lastMouse = {{ x: 0, y: 0 }};

    this.resize();
    this.computeLayout();
    this.fitView();
    this.bindEvents(tools);
    this.draw();
  }}

  resize() {{
    const rect = this.container.getBoundingClientRect();
    this.w = Math.max(300, rect.width || this.container.clientWidth || 900);
    this.h = Math.max(300, rect.height || this.container.clientHeight || 620);
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = this.w * dpr;
    this.canvas.height = this.h * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }}

  computeLayout() {{
    const N = this.nodes.length;
    if (N === 0) return;
    const area = 950 * 950;
    const k = Math.sqrt(area / Math.max(1, N)) * 0.95;
    // Susun posisi awal melingkar deterministik agar rapi
    this.nodes.forEach((n, i) => {{
      const ang = (2 * Math.PI * i) / N;
      const rad = Math.min(380, 120 + N * 2.2);
      n.x = Math.cos(ang) * rad;
      n.y = Math.sin(ang) * rad;
      n.vx = 0;
      n.vy = 0;
    }});

    const iters = N > 120 ? 95 : 140;
    let temp = 180;
    for (let it = 0; it < iters; it++) {{
      for (let i = 0; i < N; i++) {{
        this.nodes[i].vx = 0;
        this.nodes[i].vy = 0;
      }}
      // Repulsi antar node
      for (let i = 0; i < N; i++) {{
        const a = this.nodes[i];
        for (let j = i + 1; j < N; j++) {{
          const b = this.nodes[j];
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          let dist = Math.hypot(dx, dy) || 0.01;
          if (dist > 650) continue;
          const force = (k * k) / dist;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx += fx; a.vy += fy;
          b.vx -= fx; b.vy -= fy;
        }}
      }}
      // Atraksi sepanjang edge
      for (const e of this.edges) {{
        const a = this.nodeMap.get(e.from);
        const b = this.nodeMap.get(e.to);
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 0.01;
        const force = (dist * dist) / (k * 1.35);
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }}
      // Tarikan ke pusat + update posisi
      for (const n of this.nodes) {{
        n.vx -= n.x * 0.04;
        n.vy -= n.y * 0.04;
        const disp = Math.hypot(n.vx, n.vy) || 0.01;
        const step = Math.min(disp, temp);
        n.x += (n.vx / disp) * step;
        n.y += (n.vy / disp) * step;
      }}
      temp *= 0.96;
    }}
  }}

  fitView() {{
    if (this.nodes.length === 0) {{
      this.scale = 1;
      this.tx = this.w / 2;
      this.ty = this.h / 2;
      return;
    }}
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of this.nodes) {{
      minX = Math.min(minX, n.x - n.r);
      maxX = Math.max(maxX, n.x + n.r);
      minY = Math.min(minY, n.y - n.r);
      maxY = Math.max(maxY, n.y + n.r);
    }}
    const gw = Math.max(80, maxX - minX);
    const gh = Math.max(80, maxY - minY);
    this.scale = Math.min(1.6, Math.min((this.w - 110) / gw, (this.h - 90) / gh));
    this.tx = this.w / 2 - ((minX + maxX) / 2) * this.scale;
    this.ty = this.h / 2 - ((minY + maxY) / 2) * this.scale;
  }}

  toWorld(sx, sy) {{
    return {{ x: (sx - this.tx) / this.scale, y: (sy - this.ty) / this.scale }};
  }}

  findNodeAt(wx, wy) {{
    for (let i = this.nodes.length - 1; i >= 0; i--) {{
      const n = this.nodes[i];
      if (Math.hypot(wx - n.x, wy - n.y) <= n.r + 4 / this.scale) return n;
    }}
    return null;
  }}

  findEdgeAt(wx, wy) {{
    const thresh = 7 / this.scale;
    for (const e of this.edges) {{
      const a = this.nodeMap.get(e.from);
      const b = this.nodeMap.get(e.to);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y;
      const len2 = dx * dx + dy * dy;
      if (len2 === 0) continue;
      let t = ((wx - a.x) * dx + (wy - a.y) * dy) / len2;
      t = Math.max(0, Math.min(1, t));
      const px = a.x + t * dx, py = a.y + t * dy;
      if (Math.hypot(wx - px, wy - py) <= thresh) return e;
    }}
    return null;
  }}

  bindEvents(tools) {{
    tools.addEventListener("click", (ev) => {{
      const act = ev.target?.dataset?.act;
      if (!act) return;
      if (act === "fit") {{ this.fitView(); this.draw(); return; }}
      const factor = act === "in" ? 1.25 : 0.8;
      const cx = this.w / 2, cy = this.h / 2;
      this.tx = cx - (cx - this.tx) * factor;
      this.ty = cy - (cy - this.ty) * factor;
      this.scale *= factor;
      this.draw();
    }});

    this.canvas.addEventListener("wheel", (ev) => {{
      ev.preventDefault();
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left;
      const sy = ev.clientY - rect.top;
      const factor = ev.deltaY < 0 ? 1.12 : 0.89;
      this.tx = sx - (sx - this.tx) * factor;
      this.ty = sy - (sy - this.ty) * factor;
      this.scale = Math.max(0.15, Math.min(5, this.scale * factor));
      this.draw();
    }}, {{ passive: false }});

    this.canvas.addEventListener("mousedown", (ev) => {{
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const wp = this.toWorld(sx, sy);
      const hit = this.findNodeAt(wp.x, wp.y);
      this.lastMouse = {{ x: sx, y: sy }};
      if (hit) {{
        this.dragNode = hit;
      }} else {{
        this.panning = true;
      }}
    }});

    window.addEventListener("mousemove", (ev) => {{
      if (!this.dragNode && !this.panning) return;
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const dx = sx - this.lastMouse.x;
      const dy = sy - this.lastMouse.y;
      this.lastMouse = {{ x: sx, y: sy }};
      if (this.dragNode) {{
        this.dragNode.x += dx / this.scale;
        this.dragNode.y += dy / this.scale;
        this.draw();
      }} else if (this.panning) {{
        this.tx += dx;
        this.ty += dy;
        this.draw();
      }}
    }});

    window.addEventListener("mouseup", () => {{
      this.dragNode = null;
      this.panning = false;
    }});

    this.canvas.addEventListener("mousemove", (ev) => {{
      if (this.dragNode || this.panning) return;
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const wp = this.toWorld(sx, sy);
      const n = this.findNodeAt(wp.x, wp.y);
      const e = n ? null : this.findEdgeAt(wp.x, wp.y);
      if (n !== this.hoverNode || e !== this.hoverEdge) {{
        this.hoverNode = n;
        this.hoverEdge = e;
        this.draw();
      }}
      if (n) {{
        this.tooltip.innerHTML = n.tooltip;
        this.tooltip.style.display = "block";
        this.tooltip.style.left = Math.min(this.w - 350, sx + 14) + "px";
        this.tooltip.style.top = Math.min(this.h - 140, sy + 14) + "px";
      }} else if (e && e.tooltip) {{
        this.tooltip.innerHTML = e.tooltip;
        this.tooltip.style.display = "block";
        this.tooltip.style.left = Math.min(this.w - 320, sx + 14) + "px";
        this.tooltip.style.top = Math.min(this.h - 90, sy + 14) + "px";
      }} else {{
        this.tooltip.style.display = "none";
      }}
    }});

    this.canvas.addEventListener("mouseleave", () => {{
      this.hoverNode = null;
      this.hoverEdge = null;
      this.tooltip.style.display = "none";
      this.draw();
    }});
  }}

  draw() {{
    const ctx = this.ctx;
    ctx.clearRect(0, 0, this.w, this.h);
    if (this.nodes.length === 0) {{
      ctx.fillStyle = "#94a3b8";
      ctx.font = "14px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Tidak ada node/relasi yang cocok dengan filter ini.", this.w / 2, this.h / 2);
      return;
    }}

    ctx.save();
    ctx.translate(this.tx, this.ty);
    ctx.scale(this.scale, this.scale);

    const hn = this.hoverNode;
    const neighbors = hn ? this.adj.get(hn.id) : null;

    // Gambar edge
    for (const e of this.edges) {{
      const a = this.nodeMap.get(e.from);
      const b = this.nodeMap.get(e.to);
      if (!a || !b) continue;
      const isActive = hn && (e.from === hn.id || e.to === hn.id);
      ctx.save();
      if (hn && !isActive) ctx.globalAlpha = 0.08;
      else if (isActive) ctx.globalAlpha = 0.95;

      ctx.strokeStyle = isActive ? "#38bdf8" : e.color;
      ctx.lineWidth = (isActive ? Math.max(2, e.width * 1.4) : e.width) / Math.sqrt(this.scale);
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      if (this.directed) {{
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        const ax = b.x - Math.cos(ang) * (b.r + 3);
        const ay = b.y - Math.sin(ang) * (b.r + 3);
        const ah = 7 / Math.sqrt(this.scale);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - ah * Math.cos(ang - 0.42), ay - ah * Math.sin(ang - 0.42));
        ctx.lineTo(ax - ah * Math.cos(ang + 0.42), ay - ah * Math.sin(ang + 0.42));
        ctx.closePath();
        ctx.fill();
      }}
      ctx.restore();
    }}

    // Gambar node
    for (const n of this.nodes) {{
      const isRelated = !hn || n.id === hn.id || (neighbors && neighbors.has(n.id));
      ctx.save();
      if (!isRelated) ctx.globalAlpha = 0.16;
      ctx.fillStyle = n.color;
      ctx.strokeStyle = (hn && n.id === hn.id) ? "#ffffff" : "#0f172a";
      ctx.lineWidth = ((hn && n.id === hn.id) ? 3 : 1.5) / Math.sqrt(this.scale);

      ctx.beginPath();
      if (n.shape === "diamond") {{
        ctx.moveTo(n.x, n.y - n.r);
        ctx.lineTo(n.x + n.r, n.y);
        ctx.lineTo(n.x, n.y + n.r);
        ctx.lineTo(n.x - n.r, n.y);
        ctx.closePath();
      }} else {{
        ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
      }}
      ctx.fill();
      ctx.stroke();

      // Label hanya untuk node cukup besar, di-hover, atau saat zoom cukup dekat
      if (this.scale > 0.85 || n.r >= 13 || (hn && isRelated) || this.nodes.length <= 45) {{
        ctx.fillStyle = "#f1f5f9";
        ctx.font = `${{Math.max(9, 11 / Math.sqrt(this.scale))}}px system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.fillText(n.label, n.x, n.y + n.r + 12 / Math.sqrt(this.scale));
      }}
      ctx.restore();
    }}
    ctx.restore();
  }}
}}

// --- 2. GRAF SITASI PAPER KE PAPER ---
let netCitation = null;
function renderCitationGraph() {{
  const minCite = Math.max(1, Number(document.getElementById("cit-min-input").value || 1));
  const onlyInt = document.getElementById("cit-only-internal").checked;
  const q = document.getElementById("cit-search").value.trim().toLowerCase();
  markPreset("cit-presets", minCite);

  const nodeMap = new Map(DATA.citGraph.nodes.map(n => [n.id, n]));
  const edgesFiltered = DATA.citGraph.edges.filter(e => {{
    if (onlyInt && !e.in_slr) return false;
    const target = nodeMap.get(e.to);
    if (!target) return false;
    if (!target.is_slr && target.loc < minCite) return false;
    return true;
  }});

  const activeIds = new Set();
  edgesFiltered.forEach(e => {{ activeIds.add(e.from); activeIds.add(e.to); }});
  if (q) {{
    DATA.citGraph.nodes.forEach(n => {{
      if (`${{n.title}} ${{n.authors}} ${{n.journal}}`.toLowerCase().includes(q) && (n.is_slr || n.loc >= minCite)) {{
        activeIds.add(n.id);
      }}
    }});
  }}

  const visNodes = DATA.citGraph.nodes.filter(n => activeIds.has(n.id)).map(n => {{
    const hit = q && `${{n.title}} ${{n.authors}} ${{n.journal}}`.toLowerCase().includes(q);
    const color = hit ? "#ef4444" : (n.is_slr ? "#38bdf8" : (n.loc >= 3 ? "#f59e0b" : "#94a3b8"));
    return {{
      id: n.id,
      label: n.label,
      shape: n.is_slr ? "diamond" : "dot",
      r: Math.max(7, Math.min(24, 7 + n.loc * 1.4 + (n.is_slr ? 3 : 0))),
      color: color,
      tooltip: `<b>${{esc(n.title)}}</b><br>Tipe: ${{n.is_slr ? "Paper SLR" : "Referensi"}}<br>Penulis: ${{esc(n.authors)}}<br>Jurnal: ${{esc(n.journal)}} (${{esc(n.year)}})<br>Sitasi lokal: ${{n.loc}} | Global: ${{n.glob.toLocaleString("id-ID")}}`,
    }};
  }});

  const visEdges = edgesFiltered.map(e => ({{
    from: e.from,
    to: e.to,
    color: e.in_slr ? "#22c55e" : "rgba(148,163,184,0.34)",
    width: e.in_slr ? 2.2 : 0.9,
  }}));

  document.getElementById("cit-stats").textContent = `Node: ${{visNodes.length}} | Edge: ${{visEdges.length}}`;
  netCitation = new InteractiveGraph("net-citation", visNodes, visEdges, {{ directed: true }});
}}

// --- 3. GRAF KO-SITASI PAPER ---
let netPaperCocite = null;
function renderPaperCocite() {{
  const minW = Math.max(1, Number(document.getElementById("pc-min-input").value || 1));
  const q = document.getElementById("pc-search").value.trim().toLowerCase();
  markPreset("pc-presets", minW);

  const nodeMap = new Map(DATA.paperCocite.nodes.map(n => [n.id, n]));
  const edgesFiltered = DATA.paperCocite.edges.filter(e => {{
    if (e.w < minW) return false;
    if (!q) return true;
    const na = nodeMap.get(e.from);
    const nb = nodeMap.get(e.to);
    const txt = `${{na?.title || ""}} ${{na?.authors || ""}} ${{nb?.title || ""}} ${{nb?.authors || ""}}`.toLowerCase();
    return txt.includes(q);
  }});

  const activeIds = new Set();
  edgesFiltered.forEach(e => {{ activeIds.add(e.from); activeIds.add(e.to); }});

  const visNodes = DATA.paperCocite.nodes.filter(n => activeIds.has(n.id)).map(n => ({{
    id: n.id,
    label: n.label,
    shape: n.is_slr ? "diamond" : "dot",
    r: Math.max(8, Math.min(24, 8 + n.loc * 1.4)),
    color: n.is_slr ? "#38bdf8" : (n.loc >= 3 ? "#f59e0b" : "#a78bfa"),
    tooltip: `<b>${{esc(n.title)}}</b><br>Jurnal: ${{esc(n.journal)}} (${{esc(n.year)}})<br>Sitasi lokal: ${{n.loc}} | Global: ${{n.glob.toLocaleString("id-ID")}}`,
  }}));

  const maxW = Math.max(1, ...edgesFiltered.map(e => e.w));
  const visEdges = edgesFiltered.map(e => {{
    const na = nodeMap.get(e.from);
    const nb = nodeMap.get(e.to);
    return {{
      from: e.from,
      to: e.to,
      width: 0.8 + (e.w / maxW) * 3.8,
      color: "rgba(226,232,240,0.38)",
      tooltip: `<b>Ko-Sitasi Paper: ${{e.w}}x</b><br>1) ${{esc(na?.title || e.from)}}<br>2) ${{esc(nb?.title || e.to)}}`,
    }};
  }});

  document.getElementById("pc-stats").textContent = `Node: ${{visNodes.length}} | Pasangan: ${{visEdges.length}}`;
  document.querySelector("#tbl-pc tbody").innerHTML = edgesFiltered.slice(0, 100).map((e, i) => {{
    const na = nodeMap.get(e.from) || {{}};
    const nb = nodeMap.get(e.to) || {{}};
    return `<tr>
      <td>${{i + 1}}</td>
      <td><b>${{esc(na.title || e.from)}}</b><br><small style="color:#94a3b8">${{esc(na.journal || "")}} (${{esc(na.year || "")}})</small></td>
      <td><b>${{esc(nb.title || e.to)}}</b><br><small style="color:#94a3b8">${{esc(nb.journal || "")}} (${{esc(nb.year || "")}})</small></td>
      <td><b>${{e.w}}x</b></td>
    </tr>`;
  }}).join("");

  netPaperCocite = new InteractiveGraph("net-paper-cocite", visNodes, visEdges, {{ directed: false }});
}}

// --- 4. GRAF KO-SITASI JURNAL ---
let netJournalCocite = null;
function renderJournalCocite() {{
  const minW = Math.max(1, Number(document.getElementById("jc-min-input").value || 1));
  const topN = Number(document.getElementById("jc-topn").value || 25);
  markPreset("jc-presets", minW);

  const allowedJournals = new Set(DATA.journalCocite.nodes.filter(n => n.rank <= topN).map(n => n.id));
  const edgesFiltered = DATA.journalCocite.edges.filter(e =>
    e.w >= minW && allowedJournals.has(e.from) && allowedJournals.has(e.to)
  );
  const activeIds = new Set();
  edgesFiltered.forEach(e => {{ activeIds.add(e.from); activeIds.add(e.to); }});

  const visNodes = DATA.journalCocite.nodes.filter(n => activeIds.has(n.id)).map(n => ({{
    id: n.id,
    label: n.label,
    shape: "dot",
    r: Math.max(9, Math.min(26, 8 + n.cit_korpus * 0.14)),
    color: "#10b981",
    tooltip: `<b>${{esc(n.full_name)}}</b><br>Sitasi dari korpus SLR: ${{n.cit_korpus}}<br>Referensi unik: ${{n.ref_unik}}<br>Sitasi global referensi: ${{n.glob_ref.toLocaleString("id-ID")}}`,
  }}));

  const maxW = Math.max(1, ...edgesFiltered.map(e => e.w));
  const visEdges = edgesFiltered.map(e => ({{
    from: e.from,
    to: e.to,
    width: 0.8 + (e.w / maxW) * 4.2,
    color: "rgba(148,163,184,0.42)",
    tooltip: `<b>Ko-Sitasi Jurnal: ${{e.w}}x</b><br>${{esc(e.from)}} &harr; ${{esc(e.to)}}`,
  }}));

  document.getElementById("jc-stats").textContent = `Jurnal: ${{visNodes.length}} | Pasangan: ${{visEdges.length}}`;
  document.querySelector("#tbl-jc tbody").innerHTML = edgesFiltered.slice(0, 100).map((e, i) => `
    <tr>
      <td>${{i + 1}}</td>
      <td><b>${{esc(e.from)}}</b></td>
      <td><b>${{esc(e.to)}}</b></td>
      <td><b>${{e.w}}x</b></td>
    </tr>
  `).join("");

  netJournalCocite = new InteractiveGraph("net-journal-cocite", visNodes, visEdges, {{ directed: false }});
}}

// --- 5. TABEL PAPER REFERENSI & SLR ---
function renderPaperTables() {{
  const q = document.getElementById("search-paper").value.trim().toLowerCase();
  const refs = DATA.tables.refs.filter(r =>
    !q || `${{r.title}} ${{r.authors}} ${{r.journal}}`.toLowerCase().includes(q)
  );
  document.querySelector("#tbl-refs tbody").innerHTML = refs.slice(0, 80).map((r, i) => `
    <tr>
      <td>${{i + 1}}</td>
      <td><b>${{esc(r.title)}}</b></td>
      <td>${{esc(r.authors)}}</td>
      <td>${{esc(r.year)}}</td>
      <td>${{esc(r.journal)}}</td>
      <td><b>${{Number(r.sitasi_lokal_korpus || 0)}}</b></td>
      <td>${{Number(r.sitasi_global_openalex || 0).toLocaleString("id-ID")}}</td>
      <td>${{String(r.in_slr_corpus) === "True" || r.in_slr_corpus === true ? '<span class="badge badge-slr">SLR</span>' : '<span class="badge badge-ref">Referensi</span>'}}</td>
    </tr>
  `).join("");

  const slr = DATA.tables.slr.filter(r =>
    !q || `${{r.title}} ${{r.authors}} ${{r.journal}}`.toLowerCase().includes(q)
  );
  document.querySelector("#tbl-slr tbody").innerHTML = slr.map(r => `
    <tr>
      <td>${{esc(r.paper_id)}}</td>
      <td><b>${{esc(r.title)}}</b></td>
      <td>${{esc(r.year)}}</td>
      <td>${{esc(r.journal)}}</td>
      <td>${{Number(r.jumlah_referensi_terekstrak || 0)}}</td>
      <td>${{Number(r.sitasi_internal_korpus || 0)}}</td>
      <td><b>${{Number(r.sitasi_global_openalex || 0).toLocaleString("id-ID")}}</b></td>
    </tr>
  `).join("");
}}

function syncThreshold(rangeId, inputId, presetId, presets, renderFn) {{
  const r = document.getElementById(rangeId);
  const n = document.getElementById(inputId);
  const apply = (val) => {{
    const v = Math.max(1, Number(val || 1));
    r.value = v;
    n.value = v;
    renderFn();
  }};
  makePresets(presetId, presets, apply);
  r.addEventListener("input", () => apply(r.value));
  n.addEventListener("change", () => apply(n.value));
}}

// Inisialisasi
document.getElementById("journal-metric").addEventListener("change", renderJournals);
document.getElementById("search-journal").addEventListener("input", renderJournals);
document.getElementById("cit-only-internal").addEventListener("change", renderCitationGraph);
document.getElementById("cit-search").addEventListener("input", renderCitationGraph);
document.getElementById("pc-search").addEventListener("input", renderPaperCocite);
document.getElementById("jc-topn").addEventListener("change", renderJournalCocite);
document.getElementById("search-paper").addEventListener("input", renderPaperTables);

syncThreshold("cit-min-range", "cit-min-input", "cit-presets", [1, 2, 3, 4, 5, 8], renderCitationGraph);
syncThreshold("pc-min-range", "pc-min-input", "pc-presets", [1, 2, 3, 4, 5, 6], renderPaperCocite);
syncThreshold("jc-min-range", "jc-min-input", "jc-presets", [1, 2, 3, 5, 10, 15], renderJournalCocite);

renderJournals();
renderCitationGraph();
renderPaperCocite();
renderJournalCocite();
renderPaperTables();
</script>
</body>
</html>"""
    (out_dir / "index_hasil_graf.html").write_text(html, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="Ekstrak referensi & bangun graf sitasi dari hasil SLR.")
    ap.add_argument("--csv", default="Hasil_slr/hasil_gabungan.csv", help="Path ke hasil_gabungan.csv")
    ap.add_argument("--out", default="Hasil_slr", help="Folder output hasil ekstraksi & graf")
    ap.add_argument("--email", default="230411100056@student.trunojoyo.ac.id", help="Email untuk polite pool OpenAlex/Crossref")
    ap.add_argument("--max-refs", type=int, default=60, help="Maksimal node referensi di graf visualisasi")
    ap.add_argument("--min-cite", type=int, default=2, help="Minimal sitasi lokal untuk masuk graf inti")
    args = ap.parse_args()

    build_and_export(
        csv_path=Path(args.csv),
        out_dir=Path(args.out),
        email=args.email,
        max_graph_refs=args.max_refs,
        min_local_cite=args.min_cite,
    )


if __name__ == "__main__":
    main()
