#!/usr/bin/env python3
"""
Rastrea Markel Links con Chromium (JavaScript) y genera playlist.m3u.

Instalación:
    python3 -m venv .venv
    source .venv/bin/activate
    pip install playwright
    playwright install chromium

Ejecución:
    python3 markellinks_to_m3u.py
    python3 markellinks_to_m3u.py --headed
    python3 markellinks_to_m3u.py --max-pages 100 --wait 7
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import deque
from urllib.parse import urldefrag, urljoin, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


DEFAULT_URL = "https://www.markellinks.app/"
ACE_PREFIX = "acestream://"


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def m3u_text(value: str) -> str:
    return clean(value).replace('"', "'").replace("\r", " ").replace("\n", " ")


def same_site(url: str, host: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and parsed.netloc.lower() == host



def extract_page(page, page_url: str) -> tuple[list[dict[str, str]], list[str]]:
    data = page.evaluate("""
    () => {
        const items = [];

        document.querySelectorAll('.channel-card').forEach(card => {
            const name = card.querySelector('.channel-name')?.textContent?.trim()
                || 'Canal desconocido';

            const logo = card.querySelector('.channel-logo')?.src || '';

            const category = card.closest('section')?.querySelector('h2, h3')
                ?.textContent?.trim() || 'Markel Links';

            card.querySelectorAll('a.option-link[href^="acestream://"]').forEach(link => {
                items.push({
                    url: link.getAttribute('href'),
                    name: name,
                    category: category,
                    logo: logo
                });
            });
        });

        const internal = [...document.querySelectorAll('a[href]')]
            .map(a => a.href)
            .filter(href => /^https?:/i.test(href));

        return {items, internal};
    }
    """)

    items = data.get("items", [])
    links = data.get("internal", [])

    for item in items:
        if item.get("logo"):
            item["logo"] = urljoin(page_url, item["logo"])

    return items, links



def scroll_page(page, rounds: int, pause: float) -> None:
    # Activa contenido con carga diferida al desplazarse, sin pulsar enlaces.
    for _ in range(rounds):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(int(pause * 1000))
    page.evaluate("window.scrollTo(0, 0)")


def crawl(start_url: str, max_pages: int, wait_seconds: float,
          headed: bool) -> list[dict[str, str]]:
    parsed = urlparse(start_url)
    host = parsed.netloc.lower()
    queue = deque([start_url])
    visited: set[str] = set()
    collected: dict[str, dict[str, str]] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()
        page.set_default_timeout(15000)

        while queue and len(visited) < max_pages:
            url = urldefrag(queue.popleft())[0]
            if url in visited:
                continue
            visited.add(url)

            print(f"[{len(visited)}/{max_pages}] Abriendo {url}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except PlaywrightTimeoutError:
                print("  [AVISO] La navegación tardó demasiado; inspecciono lo que haya cargado.")
            except Exception as exc:
                print(f"  [AVISO] No se pudo abrir: {exc}")
                continue

            # Algunas webs mantienen conexiones abiertas y nunca alcanzan networkidle.
            page.wait_for_timeout(int(wait_seconds * 1000))
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except PlaywrightTimeoutError:
                pass

            scroll_page(page, rounds=4, pause=0.7)
            page.wait_for_timeout(500)

            try:
                items, internal_links = extract_page(page, page.url)
            except Exception as exc:
                print(f"  [AVISO] Error leyendo el DOM: {exc}")
                continue

            print(f"  Encontrados: {len(items)} enlace(s) AceStream")
            for item in items:
                collected.setdefault(item["url"], item)

            for link in internal_links:
                target = urldefrag(link)[0]
                if same_site(target, host) and target not in visited:
                    queue.append(target)

        context.close()
        browser.close()

    return list(collected.values())


def write_m3u(items: list[dict[str, str]], output: str) -> None:
    with open(output, "w", encoding="utf-8", newline="\n") as f:
        f.write("#EXTM3U\n")
        for item in items:
            name = m3u_text(item.get("name", "")) or "Enlace AceStream"
            category = m3u_text(item.get("category", "")) or "Markel Links"
            logo = m3u_text(item.get("logo", ""))
            attrs = [f'tvg-name="{name}"', f'group-title="{category}"']
            if logo:
                attrs.append(f'tvg-logo="{logo}"')
            f.write(f"#EXTINF:-1 {' '.join(attrs)},{name}\n")
            f.write(item["url"].replace("acestream://", "http://127.0.0.1:6878/ace/getstream?id=", 1) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extrae enlaces AceStream del DOM renderizado y crea una lista M3U."
    )
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--output", default="ml.m3u")
    parser.add_argument("--max-pages", type=int, default=80)
    parser.add_argument("--wait", type=float, default=5.0,
                        help="Segundos de espera tras cargar cada página.")
    parser.add_argument("--headed", action="store_true",
                        help="Muestra Chromium mientras trabaja.")
    args = parser.parse_args()

    try:
        items = crawl(args.url, max(1, args.max_pages),
                      max(0.0, args.wait), args.headed)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        print("Comprueba que has instalado Chromium con: playwright install chromium",
              file=sys.stderr)
        return 1

    if not items:
        print(
            "\nNo se han encontrado enlaces AceStream. Puede que la web requiera "
            "interacción adicional o que los enlaces se inserten al abrir cada evento.",
            file=sys.stderr,
        )
        return 2

    write_m3u(items, args.output)
    print(f"\nLista creada: {args.output}")
    print(f"Total de enlaces únicos: {len(items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
