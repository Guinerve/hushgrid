"""Operating modes: the hook for Faultline (build 5).

A mode is the set of sources in service in one interval. Each scheduled interval names its mode.

* If the site declares ``modes:``, those are the only modes the dispatcher may enter, and their
  ``id`` values are the names it reports. Give them the same ids as the Faultline modes.
* If the site declares none, a mode is named automatically from the running generators and the
  battery, joined by ``+`` in site order, for example ``G1+G3+BESS``. A battery-only interval is
  ``BESS``. PV is in service in every automatic mode.

``dispatch(site, horizon, allowed_modes=[...])`` restricts the choice. Build 5 can pass the
modes that Faultline verified (``faultline.passing_modes(net, include_mismatch=True)``), either
one list for every interval or one list per interval. Hushgrid does not import Faultline.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import combinations

from .site import ModeDef, Site

SEP = "+"


def auto_mode_name(site: Site, on_gens: Sequence[str], battery: bool = True) -> str:
    on = set(on_gens)
    parts = [g for g in site.gen_ids if g in on]
    if battery and site.battery is not None:
        parts.append(site.battery.id)
    return SEP.join(parts) if parts else "none"


def parse_auto_mode(site: Site, name: str) -> ModeDef:
    """Turn an automatic name such as ``G1+BESS`` back into a mode definition."""
    if site.modes:
        for m in site.modes:
            if m.id == name:
                return m
        raise ValueError(f"mode {name!r} is not declared in the site")
    tokens = [] if name == "none" else name.split(SEP)
    bat_id = site.battery.id if site.battery else None
    gens = []
    battery = False
    for tok in tokens:
        if tok == bat_id:
            battery = True
        elif tok in site.gen_ids:
            gens.append(tok)
        else:
            raise ValueError(f"mode {name!r}: unknown source {tok!r}")
    return ModeDef(name, tuple(gens), battery, True)


def all_auto_modes(site: Site) -> list[ModeDef]:
    """Every combination of generators, with the battery in service if the site has one."""
    out = []
    ids = site.gen_ids
    for k in range(len(ids) + 1):
        for combo in combinations(ids, k):
            if not combo and site.battery is None:
                continue
            out.append(ModeDef(auto_mode_name(site, combo), combo, site.battery is not None))
    return out


def mode_universe(site: Site) -> list[ModeDef]:
    return list(site.modes) if site.modes else all_auto_modes(site)


def grid_forming_ok(mode: ModeDef) -> bool:
    """An island needs a generator or the battery (assumed grid-forming) in service."""
    return bool(mode.generators) or mode.battery


def resolve_allowed(site: Site, allowed, n: int) -> list[list[ModeDef]] | None:
    """Normalise ``allowed_modes`` to one list of mode definitions per interval.

    ``allowed`` may be ``None``, a list of names (every interval) or a list of ``n`` lists.
    Returns ``None`` when no mode constraint applies (no declared modes and no list given).
    """
    if allowed is None:
        if not site.modes:
            return None
        per = [m for m in site.modes if grid_forming_ok(m)]
        return [per] * n
    allowed = list(allowed)
    if allowed and all(isinstance(a, str) for a in allowed):
        defs = [parse_auto_mode(site, a) for a in allowed]
        defs = [m for m in defs if grid_forming_ok(m)]
        if not defs:
            raise ValueError("no allowed mode has a grid-forming source")
        return [defs] * n
    if len(allowed) != n:
        raise ValueError(f"per-interval allowed_modes needs {n} lists, got {len(allowed)}")
    out = []
    for i, names in enumerate(allowed):
        defs = [m for m in (parse_auto_mode(site, a) for a in names) if grid_forming_ok(m)]
        if not defs:
            raise ValueError(f"interval {i}: no allowed mode has a grid-forming source")
        out.append(defs)
    return out


def faultline_sources(site: Site, mode: ModeDef) -> list[str]:
    """Source ids in service in a mode, in the form a Faultline ``modes:`` entry uses."""
    src = list(mode.generators)
    if mode.battery and site.battery is not None:
        src.append(site.battery.id)
    if mode.pv and site.pv_capacity_kw > 0:
        src.append(site.pv_id)
    return src


def mode_table(site: Site) -> list[dict]:
    """Faultline-style ``{id, sources}`` entries for every mode the dispatcher may enter."""
    return [
        {"id": m.id, "sources": faultline_sources(site, m)}
        for m in mode_universe(site)
        if grid_forming_ok(m)
    ]
