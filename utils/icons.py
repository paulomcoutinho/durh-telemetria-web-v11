# standalone: ui_tema.py → CardButton.set_custom_icon (SVG monocromático)
# SAMSE-master design port: FontAwesome 6 como primário, SVG inline como fallback
# Regra: usar <i class="fa-..."> sempre que possível, SVG para ícones custom

import streamlit as st

# ── Mapa de ícones: nome → (FontAwesome class, SVG fallback) ─────────────
# Prioridade: FA via CDN (já carregado no theme.py). SVG é fallback.
_ICON_MAP: dict[str, tuple[str, str]] = {
    "dashboard": (
        "fa-solid fa-gauge-high",
        '<svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
    ),
    "monitor": (
        "fa-solid fa-chart-line",
        '<svg viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    ),
    "map": (
        "fa-solid fa-map",
        '<svg viewBox="0 0 24 24"><polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6"/><line x1="8" y1="2" x2="8" y2="18"/><line x1="16" y1="6" x2="16" y2="22"/></svg>',
    ),
    "users": (
        "fa-solid fa-users",
        '<svg viewBox="0 0 24 24"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
    ),
    "user": (
        "fa-solid fa-user",
        '<svg viewBox="0 0 24 24"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
    ),
    "sensor": (
        "fa-solid fa-wifi",
        '<svg viewBox="0 0 24 24"><path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><line x1="12" y1="20" x2="12" y2="20"/></svg>',
    ),
    "database": (
        "fa-solid fa-database",
        '<svg viewBox="0 0 24 24"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>',
    ),
    "settings": (
        "fa-solid fa-gear",
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    ),
    "log-out": (
        "fa-solid fa-right-from-bracket",
        '<svg viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>',
    ),
    "alert": (
        "fa-solid fa-triangle-exclamation",
        '<svg viewBox="0 0 24 24"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
    ),
    "check-circle": (
        "fa-solid fa-circle-check",
        '<svg viewBox="0 0 24 24"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>',
    ),
    "download": (
        "fa-solid fa-download",
        '<svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    ),
    "filter": (
        "fa-solid fa-filter",
        '<svg viewBox="0 0 24 24"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>',
    ),
    "layers": (
        "fa-solid fa-layer-group",
        '<svg viewBox="0 0 24 24"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>',
    ),
    "edit-2": (
        "fa-solid fa-pen",
        '<svg viewBox="0 0 24 24"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>',
    ),
    "trash-2": (
        "fa-solid fa-trash-can",
        '<svg viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>',
    ),
    "eye": (
        "fa-solid fa-eye",
        '<svg viewBox="0 0 24 24"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>',
    ),
    "map-pin": (
        "fa-solid fa-location-dot",
        '<svg viewBox="0 0 24 24"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>',
    ),
    "refresh-cw": (
        "fa-solid fa-rotate",
        '<svg viewBox="0 0 24 24"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>',
    ),
    "search": (
        "fa-solid fa-magnifying-glass",
        '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
    ),
    "bell": (
        "fa-solid fa-bell",
        '<svg viewBox="0 0 24 24"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>',
    ),
    "activity": (
        "fa-solid fa-chart-simple",
        '<svg viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    ),
    "sort": (
        "fa-solid fa-arrow-up-wide-short",
        '<svg viewBox="0 0 24 24"><polyline points="17 11 12 6 7 11"/><polyline points="7 13 12 18 17 13"/></svg>',
    ),
    "droplet": (
        "fa-solid fa-droplet",
        '<svg viewBox="0 0 24 24"><path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/></svg>',
    ),
    "plus": (
        "fa-solid fa-plus",
        '<svg viewBox="0 0 24 24"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
    ),
    "xmark": (
        "fa-solid fa-xmark",
        '<svg viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    ),
    "key": (
        "fa-solid fa-key",
        '<svg viewBox="0 0 24 24"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.78 7.78 5.5 5.5 0 0 1 7.78-7.78zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>',
    ),
    # ── Ícones temáticos portados do standalone (ui_tema.py → CardButton) ──
    # SVGs idênticos aos do TelaInicial (monocromáticos, stroke via currentColor).
    "monitoramento": (
        "fa-solid fa-wave-square",
        '<svg viewBox="0 0 24 24"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
    ),
    "gestao": (
        "fa-solid fa-folder-plus",
        '<svg viewBox="0 0 24 24"><path d="M21 12V7a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h7"/><path d="M16 19h6M19 16v6"/></svg>',
    ),
    "medidor": (
        "fa-solid fa-gauge",
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/><circle cx="12" cy="12" r="3"/></svg>',
    ),
}

# ── Ícones adicionais SAMSE (do FontAwesome 4, mapeados para FA6) ───────
_ICON_MAP["i-support"] = ("fa-regular fa-circle-question", _ICON_MAP["alert"][1])
_ICON_MAP["i-logout"] = _ICON_MAP["log-out"]
_ICON_MAP["i-cube"] = ("fa-solid fa-cube", _ICON_MAP["database"][1])
_ICON_MAP["i-map2"] = ("fa-solid fa-map", _ICON_MAP["map"][1])
_ICON_MAP["i-domain3"] = ("fa-solid fa-building", _ICON_MAP["database"][1])
_ICON_MAP["i-stack2"] = ("fa-solid fa-chart-simple", _ICON_MAP["activity"][1])
_ICON_MAP["i-stack3"] = ("fa-solid fa-layer-group", _ICON_MAP["layers"][1])
_ICON_MAP["i-folder-upload"] = ("fa-solid fa-folder-open", _ICON_MAP["database"][1])
_ICON_MAP["i-folder2"] = ("fa-solid fa-folder", _ICON_MAP["database"][1])
_ICON_MAP["i-upload4"] = ("fa-solid fa-upload", _ICON_MAP["download"][1])
_ICON_MAP["i-graph"] = ("fa-solid fa-chart-bar", _ICON_MAP["dashboard"][1])
_ICON_MAP["i-file-check"] = ("fa-regular fa-file-lines", _ICON_MAP["edit-2"][1])
_ICON_MAP["i-history"] = ("fa-solid fa-clock-rotate-left", _ICON_MAP["sort"][1])
_ICON_MAP["i-users3"] = ("fa-solid fa-user-group", _ICON_MAP["users"][1])
_ICON_MAP["i-circle-sm"] = ("fa-solid fa-circle", _ICON_MAP["alert"][1])
_ICON_MAP["i-arrow-right5"] = ("fa-solid fa-chevron-right", _ICON_MAP["sort"][1])


def icon(name: str, size: int = 18, css_class: str = "") -> str:
    """Retorna HTML de ícone — FontAwesome preferencialmente, SVG como fallback.

    Args:
        name: Nome do ícone (ex: 'dashboard', 'user', 'droplet')
        size: Tamanho em pixels (usado apenas para fallback SVG)
        css_class: Classes CSS extras

    Returns:
        String HTML (<i> para FA, <svg> para fallback)
    """
    entry = _ICON_MAP.get(name)
    if entry is None:
        entry = _ICON_MAP["alert"]

    fa_class, svg_fallback = entry
    cls = f"icon {css_class}".strip()

    # Sempre usar FontAwesome (já carregado via CDN no theme.py)
    return (
        f'<i class="{fa_class} {cls}" style="font-size:{size}px;"></i>'
    )


def icon_svg(name: str, size: int = 18, css_class: str = "") -> str:
    """Retorna SVG inline puro (sem FontAwesome).
    Útil quando FA não está disponível (ex: ambientes offline ou restritos).
    """
    entry = _ICON_MAP.get(name)
    if entry is None:
        entry = _ICON_MAP["alert"]

    _, svg_body = entry
    cls = f"icon {css_class}".strip()

    # As entradas do mapa guardam um <svg> completo; aqui usamos apenas o
    # conteúdo interno (paths) para reaplicar nosso próprio wrapper com
    # stroke=currentColor (ícone monocromático que herda a cor do texto).
    body = svg_body.strip()
    if body.startswith("<svg"):
        body = body[body.index(">") + 1 : body.rindex("</svg>")]

    return (
        f'<svg class="{cls}" width="{size}" height="{size}" '
        f'xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round">'
        f'{body}</svg>'
    )
