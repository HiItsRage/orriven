"""Domain simulation profiles, biome presets, templates, and prompt inference."""

from __future__ import annotations

import re
from typing import Any, Literal

BiomeKind = Literal[
    "sanctum",
    "island",
    "research_lab",
    "ecosystem",
    "urban_grid",
    "cyber_network",
    "orbital_space",
    "warehouse_swarm",
    "custom",
]
GroundStyle = Literal[
    "terrain",
    "ocean_island",
    "grid_floor",
    "urban_pavement",
    "space_void",
    "water_basin",
    "quantum_field",
    "reaction_vessel",
]
TerrainShape = Literal["circle", "rectangle", "rounded_rect", "sphere"]
SimulationScale = Literal[
    "quantum",
    "atomic",
    "molecular",
    "cellular",
    "organism",
    "human_scale",
    "planetary",
    "cosmic",
    "abstract",
]
SimulationMode = Literal[
    "physics",
    "chemistry",
    "biological",
    "ecological",
    "social",
    "historical",
    "economic",
    "observational",
    "fictional",
]
ActorBehavior = Literal["goto", "patrol", "orbit", "wander", "roam", "idle"]
OrrivenMotionMode = Literal["roam", "inspect", "orbit", "anchor"]

VALID_GROUND_STYLES: set[str] = {
    "terrain",
    "ocean_island",
    "grid_floor",
    "urban_pavement",
    "space_void",
    "water_basin",
    "quantum_field",
    "reaction_vessel",
}
VALID_TERRAIN_SHAPES: set[str] = {"circle", "rectangle", "rounded_rect", "sphere"}
VALID_SCALES: set[str] = {
    "quantum",
    "atomic",
    "molecular",
    "cellular",
    "organism",
    "human_scale",
    "planetary",
    "cosmic",
    "abstract",
}
VALID_MODES: set[str] = {
    "physics",
    "chemistry",
    "biological",
    "ecological",
    "social",
    "historical",
    "economic",
    "observational",
    "fictional",
}
VALID_INTERACTION_KINDS: set[str] = {"bond", "force", "orbit", "reaction", "message", "flow"}
VALID_SYSTEMS: tuple[str, ...] = (
    "gravity_orbital",
    "electrostatics",
    "kinetics_thermodynamics",
    "ecology_trophic",
    "contagion",
    "social_trust",
    "logistics_economy",
    "scalar_field",
    "custom_rules",
)
_VOLUMETRIC_GROUND_STYLES: set[str] = {"quantum_field", "reaction_vessel", "space_void"}
_VOLUMETRIC_SCALES: set[str] = {"quantum", "atomic", "molecular", "planetary", "cosmic"}

VALID_BIOMES: set[str] = {
    "sanctum",
    "island",
    "research_lab",
    "ecosystem",
    "urban_grid",
    "cyber_network",
    "orbital_space",
    "warehouse_swarm",
    "custom",
}


def _z(
    zid: str, label: str, x: float, z: float, radius: float = 1.35, color: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {"id": zid, "label": label, "x": x, "z": z, "radius": radius}
    if color is not None:
        out["color"] = color
    return out


def _s(
    sid: str,
    shape: str,
    label: str,
    x: float,
    z: float,
    scale: float = 1.0,
    color: str | None = None,
    animate: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": sid,
        "shape": shape,
        "label": label,
        "x": x,
        "z": z,
        "scale": scale,
    }
    if color is not None:
        out["color"] = color
    if animate is not None:
        out["animate"] = animate
    return out


_BIOME_PRESETS: dict[str, dict[str, Any]] = {
    "research_lab": {
        "title": "Autonomous Research Lab",
        "accent_color": "#2ec4b6",
        "ambient_color": "#0f1924",
        "floor_radius": 6.5,
        "zones": [
            _z("intake", "Hypothesis Bay", -3.2, -2.2),
            _z("compute", "Compute Bench", 3.1, -2.1),
            _z("verify", "Validation Chamber", 0.0, 3.4, 1.5),
        ],
        "structures": [
            _s("rack_1", "rack", "Cluster Array A", 3.4, -2.6, 1.1),
            _s("rack_2", "rack", "Cluster Array B", 2.4, -2.9, 1.0),
            _s("pod_1", "pod", "Telemetry Pod", -3.4, -2.4, 1.05),
            _s("chamber", "pod", "Verification Core", 0.0, 3.8, 1.25),
        ],
    },
    "ecosystem": {
        "title": "Ecological Habitat",
        "accent_color": "#34d399",
        "ambient_color": "#0d1a14",
        "floor_radius": 7.0,
        "zones": [
            _z("meadow", "Foraging Meadow", -3.1, 1.8, 1.6, "#34d399"),
            _z("stream", "Water Basin", 2.6, 2.2, 1.4, "#38bdf8"),
            _z("canopy", "North Canopy", 0.2, -3.4, 1.5, "#f59e0b"),
        ],
        "structures": [
            _s("tree_1", "tree", "Ancient Pine", -3.8, -1.8, 1.25),
            _s("tree_2", "tree", "Grove Canopy", 0.8, -3.8, 1.15),
            _s("tree_3", "tree", "South Oak", -2.2, 3.5, 1.05),
            _s("tree_4", "tree", "East Sapling", 4.1, -0.9, 0.95),
        ],
    },
    "urban_grid": {
        "title": "Urban Mobility Grid",
        "accent_color": "#e07038",
        "ambient_color": "#131620",
        "floor_radius": 7.2,
        "zones": [
            _z("downtown", "Central Transit Hub", 0.0, 0.0),
            _z("north_sector", "North District", -3.2, -3.0),
            _z("port_sector", "East Logistics", 3.4, 2.8, 1.4),
        ],
        "structures": [
            _s("b1", "building", "Tower Alpha", -3.6, -3.4, 1.35),
            _s("b2", "building", "Exchange Spire", 3.5, -2.8, 1.55),
            _s("b3", "building", "Civic Block", -3.2, 3.2, 1.1),
            _s("b4", "building", "Relay Depot", 3.6, 3.3, 1.2),
        ],
    },
    "cyber_network": {
        "title": "Cyber Mesh Topology",
        "accent_color": "#38bdf8",
        "ambient_color": "#0b111d",
        "floor_radius": 6.8,
        "zones": [
            _z("edge", "Ingress Gateway", -3.8, 0.0, 1.3, "#f59e0b"),
            _z("firewall", "Firewall DMZ", 0.0, -2.9, 1.35, "#2ec4b6"),
            _z("vault", "Core Data Vault", 3.6, 0.4, 1.4, "#fb7185"),
        ],
        "structures": [
            _s("gw", "pod", "Edge Router", -4.0, 0.0, 1.15),
            _s("fw", "rack", "Inspection Node", 0.0, -3.2, 1.25),
            _s("db", "rack", "Core Vault", 3.8, 0.4, 1.35),
        ],
    },
    "orbital_space": {
        "title": "Orbital Trajectory Field",
        "accent_color": "#818cf8",
        "ambient_color": "#070912",
        "floor_radius": 7.5,
        "zones": [
            _z("leo", "Low Orbit Ring", 0.0, -2.8, 1.3, "#818cf8"),
            _z("lagrange", "Relay Station L1", 3.5, 1.8, 1.3, "#2ec4b6"),
            _z("deep", "Deep Sensor Probe", -3.6, 2.4, 1.3, "#e07038"),
        ],
        "structures": [
            _s("planet", "sphere", "Orbital Core", 0.0, 0.0, 0.72, "#4f46e5"),
            _s("station", "torus", "Docking Ring", 3.6, 2.0, 1.0, None, "spin"),
            _s("beacon", "octahedron", "Telemetry Buoy", -3.6, 2.5, 0.9, None, "hover"),
        ],
    },
    "island": {
        "title": "Island Simulation Environment",
        "accent_color": "#2ec4b6",
        "ambient_color": "#1a3b2b",
        "floor_radius": 7.6,
        "water_surround": True,
        "zones": [
            _z("landing_cove", "Landing Cove", -3.4, 2.5, 1.35, "#f59e0b"),
            _z("freshwater_spring", "Freshwater Spring", 0.5, -2.4, 1.3, "#38bdf8"),
            _z("shelter_site", "Shelter Clearing", 3.1, 1.3, 1.45, "#2ec4b6"),
            _z("timber_grove", "Timber Grove", -2.2, -2.8, 1.4, "#34d399"),
        ],
        "structures": [
            _s("palm_1", "palm", "Cove Palm", -3.9, 1.9, 1.2, "#34d399"),
            _s("palm_2", "palm", "Beach Palm", -2.7, 3.4, 1.05, "#34d399"),
            _s("tree_1", "tree", "Inland Pine", -2.5, -2.9, 1.25, "#22c55e"),
            _s("tree_2", "tree", "Ridge Pine", -1.4, -3.6, 1.1, "#22c55e"),
            _s("rock_1", "rock", "Basalt Outcrop", 2.2, -2.8, 1.15, "#64748b"),
            _s("spring_pond", "pond", "Spring Basin", 0.5, -2.4, 1.1, "#38bdf8"),
            _s("shelter_base", "shelter", "Camp Shelter", 3.1, 1.3, 1.05, "#f59e0b"),
            _s("campfire_1", "fire", "Campfire Hearth", 2.0, 2.0, 0.95, "#f97316", "hover"),
        ],
    },
    "warehouse_swarm": {
        "title": "Autonomous Fulfillment Arena",
        "accent_color": "#f59e0b",
        "ambient_color": "#111319",
        "floor_radius": 6.8,
        "zones": [
            _z("inbound", "Inbound Dock", -3.6, -2.2),
            _z("aisles", "Storage Aisles", 0.0, 0.0, 1.4),
            _z("outbound", "Dispatch Bay", 3.6, 2.2),
        ],
        "structures": [
            _s("shelf_a", "rack", "Rack Row A", -1.5, -2.6, 1.15),
            _s("shelf_b", "rack", "Rack Row B", 1.6, -2.6, 1.15),
            _s("shelf_c", "rack", "Rack Row C", -1.5, 2.6, 1.15),
            _s("shelf_d", "rack", "Rack Row D", 1.6, 2.6, 1.15),
        ],
    },
}

SIMULATION_PRESETS: list[dict[str, Any]] = [
    {
        "preset_id": "orbital_gravity",
        "title": "Planetary N-Body Orbit",
        "description": (
            "Newtonian gravitation & angular momentum conservation around a central mass."
        ),
        "biome": "orbital_space",
        "ground_style": "space_void",
        "terrain_shape": "sphere",
        "scale": "planetary",
        "simulation_mode": "physics",
        "laws": ["newtonian_gravitation", "conservation_of_angular_momentum", "orbital_mechanics"],
        "default_actor_kind": "planet",
        "parameters": {"gravity_g": 1.2, "damping": 0.0, "dt": 0.08},
    },
    {
        "preset_id": "chemical_reactor",
        "title": "Thermal Reaction Vessel",
        "description": (
            "Arrhenius collision kinetics, mass conservation, and product yield balance."
        ),
        "biome": "research_lab",
        "ground_style": "reaction_vessel",
        "terrain_shape": "rectangle",
        "scale": "molecular",
        "simulation_mode": "chemistry",
        "laws": ["conservation_of_mass", "stoichiometry", "collision_kinetics"],
        "default_actor_kind": "molecule",
        "parameters": {"temperature_k": 420.0, "reaction_rate": 0.65, "dt": 0.06},
    },
    {
        "preset_id": "predator_prey",
        "title": "Predator-Prey Ecosystem",
        "description": "Terrain elevation, spatial foraging, metabolic burn, and trophic dynamics.",
        "biome": "ecosystem",
        "ground_style": "terrain",
        "terrain_shape": "circle",
        "scale": "organism",
        "simulation_mode": "ecological",
        "laws": ["trophic_energy_balance", "foraging_cost", "spatial_territory"],
        "default_actor_kind": "animal",
        "parameters": {"forage_yield": 1.1, "metabolic_burn": 0.25, "dt": 0.08},
    },
    {
        "preset_id": "quantum_well",
        "title": "Coulomb Atomic Field",
        "description": "Charged particle electrostatics and shell-quantized harmonic oscillation.",
        "biome": "custom",
        "ground_style": "quantum_field",
        "terrain_shape": "sphere",
        "scale": "atomic",
        "simulation_mode": "physics",
        "laws": ["coulomb_electrostatics", "shell_quantization", "energy_conservation"],
        "default_actor_kind": "atom",
        "parameters": {"coulomb_k": 1.4, "damping": 0.02, "dt": 0.05},
    },
    {
        "preset_id": "historical_diplomacy",
        "title": "Historical Factions & Logistics",
        "description": (
            "NetworkX diplomacy graphs, rumor propagation, and SimPy caravan throughput."
        ),
        "biome": "custom",
        "ground_style": "terrain",
        "terrain_shape": "circle",
        "scale": "human_scale",
        "simulation_mode": "historical",
        "laws": ["faction_diplomacy", "logistics_attrition", "resource_scarcity"],
        "default_actor_kind": "humanoid",
        "parameters": {"trust_decay": 0.12, "rumor_radius": 2.4, "dt": 0.1},
    },
    {
        "preset_id": "cellular_basin",
        "title": "Microbial Chemotaxis Basin",
        "description": "Brownian fluid diffusion, nutrient gradients, and cellular binding.",
        "biome": "custom",
        "ground_style": "water_basin",
        "terrain_shape": "circle",
        "scale": "cellular",
        "simulation_mode": "biological",
        "laws": ["brownian_diffusion", "chemotaxis", "membrane_binding"],
        "default_actor_kind": "cell",
        "parameters": {"diffusion_k": 0.35, "metabolic_burn": 0.15, "dt": 0.07},
    },
]

_DIMS_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(m|meters|meter|km|units|tiles|ft)?\s*"
    r"(?:x|×|by)\s*(\d+(?:\.\d+)?)\s*(m|meters|meter|km|units|tiles|ft)?\b",
    re.IGNORECASE,
)


def extract_goal_dimensions(goal: str) -> tuple[float, float, str] | None:
    """Extract explicit width × depth dimensions from a simulation prompt if present."""
    match = _DIMS_RE.search(goal or "")
    if not match:
        return None
    try:
        w = float(match.group(1))
        d = float(match.group(3))
    except ValueError:
        return None
    if w < 5.0 or d < 5.0 or w > 50000.0 or d > 50000.0:
        return None
    unit = (match.group(4) or match.group(2) or "m").lower()
    if unit in ("meters", "meter"):
        unit = "m"
    w_str = f"{int(w)}" if w.is_integer() else f"{w:g}"
    d_str = f"{int(d)}" if d.is_integer() else f"{d:g}"
    return w, d, f"{w_str}{unit} × {d_str}{unit}"


def infer_simulation_profile(goal: str) -> dict[str, Any]:
    """Infer scale, scientific/observational mode, governing laws, and 3D ground morphology."""
    lower = (goal or "").lower()
    biome = infer_biome_from_goal(goal)
    ground_style, terrain_shape = infer_ground_profile(goal, biome)

    is_fictional = any(
        k in lower
        for k in ("fictional", "fantasy", "magic", "arcane", "mana", "dragon", "portal", "wizard")
    )
    is_quantum_atomic = any(
        k in lower
        for k in (
            "quantum",
            "atom",
            "electron",
            "proton",
            "neutron",
            "bohr",
            "orbital shell",
            "photon",
            "quark",
            "qubit",
            "hydrogen",
            "helium",
        )
    )
    is_chemistry = any(
        k in lower
        for k in (
            "chemistry",
            "chemical",
            "molecule",
            "reaction",
            "stoichiometr",
            "covalent",
            "ionic bond",
            "enthalpy",
            "catalyst",
            "titration",
            "combustion",
            "ideal gas",
            "h2o",
            "co2",
            "acid",
            "beaker",
            "reaction vessel",
        )
    )
    is_surface_rover = any(
        k in lower for k in ("rover", "canyon", "terrain", "surface", "landfill", "desert")
    )
    is_cosmic = any(
        k in lower
        for k in (
            "galaxy",
            "black hole",
            "nebula",
            "solar system",
            "star ",
            "stars",
            "planet",
            "kepler",
            "astrophys",
            "supernova",
            "moon",
            "asteroid",
            "gravity well",
            "n-body",
        )
    )
    is_cellular = any(
        k in lower
        for k in (
            "cell",
            "cellular",
            "bacteria",
            "virus",
            "immune",
            "macrophage",
            "dna",
            "rna",
            "enzyme",
            "protein",
            "mitosis",
            "neuron",
            "synapse",
        )
    )
    is_physics = any(
        k in lower
        for k in (
            "physics",
            "pendulum",
            "projectile",
            "collision",
            "momentum",
            "kinematic",
            "thermodynamic",
            "fluid",
            "brownian",
            "electromagnet",
            "gravity",
            "newtons law",
            "newtonian",
            "force",
        )
    )
    is_ecological = any(
        k in lower
        for k in (
            "animal",
            "wolf",
            "wolves",
            "deer",
            "fox",
            "bird",
            "flock",
            "fish",
            "predator",
            "prey",
            "wildlife",
            "ecosystem",
            "coral",
            "reef",
            "herd",
        )
    )
    is_historical = any(
        k in lower
        for k in (
            "historical",
            "history",
            "medieval",
            "ancient",
            "empire",
            "kingdom",
            "rome",
            "diplomacy",
            "geopolitic",
            "treaty",
            "dynasty",
            "warfare",
            "siege",
            "civilization",
            "colonial",
        )
    )
    is_economic = any(
        k in lower
        for k in (
            "economy",
            "economic",
            "market crash",
            "trade route",
            "supply chain",
            "inflation",
            "merchant",
            "tariff",
        )
    )
    is_humanoid = any(
        k in lower
        for k in (
            "human",
            "humanoid",
            "person",
            "people",
            "survivor",
            "castaway",
            "villager",
            "citizen",
            "doctor",
            "patient",
            "soldier",
            "astronaut",
            "crowd",
            "evacuat",
            "triage",
            "hospital",
            "market",
            "negotiat",
        )
    )

    scale: SimulationScale = "human_scale"
    simulation_mode: SimulationMode = "observational"
    laws: list[str] = ["emergent_agent_behavior", "spatial_state_continuity"]
    default_actor_kind = "drone"

    if is_quantum_atomic:
        scale = "quantum" if any(q in lower for q in ("quantum", "qubit", "wave")) else "atomic"
        simulation_mode = "physics"
        ground_style = "quantum_field"
        terrain_shape = "sphere"
        biome = "custom"
        default_actor_kind = "atom"
        laws = [
            "coulomb_electrostatics",
            "shell_quantization",
            "energy_conservation",
        ]
    elif is_chemistry:
        scale = "molecular"
        simulation_mode = "chemistry"
        ground_style = "reaction_vessel"
        terrain_shape = "rectangle"
        biome = "research_lab" if "lab" in lower else "custom"
        default_actor_kind = "molecule"
        laws = [
            "conservation_of_mass",
            "stoichiometry",
            "collision_kinetics",
            "thermodynamics",
        ]
    elif is_cosmic and not is_surface_rover:
        scale = (
            "cosmic"
            if any(k in lower for k in ("galaxy", "black hole", "nebula", "star ", "supernova"))
            else "planetary"
        )
        simulation_mode = "physics"
        ground_style = "space_void"
        terrain_shape = "sphere"
        if biome != "orbital_space":
            biome = "orbital_space"
        default_actor_kind = "planet" if scale == "planetary" else "star"
        laws = [
            "newtonian_gravitation",
            "conservation_of_angular_momentum",
            "orbital_mechanics",
        ]
    elif is_cellular:
        scale = "cellular"
        simulation_mode = "biological"
        ground_style = "water_basin"
        terrain_shape = "circle"
        biome = "custom"
        default_actor_kind = "cell"
        laws = ["brownian_diffusion", "chemotaxis", "membrane_binding"]
    elif is_ecological:
        scale = "organism"
        simulation_mode = "ecological"
        if any(k in lower for k in ("bird", "flock", "avian")):
            default_actor_kind = "bird"
        elif any(k in lower for k in ("fish", "reef", "coral", "shark", "whale", "ocean")):
            default_actor_kind = "fish"
        else:
            default_actor_kind = "animal"
        laws = ["trophic_energy_balance", "foraging_cost", "spatial_territory"]
    elif is_physics or is_surface_rover:
        scale = "human_scale"
        simulation_mode = "physics"
        default_actor_kind = "rover" if is_surface_rover else "drone"
        laws = ["newtons_laws", "conservation_of_momentum", "energy_conservation"]
    elif is_historical:
        scale = "human_scale"
        simulation_mode = "historical"
        default_actor_kind = "humanoid"
        laws = ["faction_diplomacy", "logistics_attrition", "resource_scarcity"]
    elif is_economic:
        scale = "human_scale"
        simulation_mode = "economic"
        default_actor_kind = "humanoid"
        laws = ["supply_demand_clearing", "tax_redistribution", "network_trust"]
    elif is_humanoid or biome in ("island", "urban_grid"):
        scale = "human_scale"
        simulation_mode = (
            "observational"
            if any(k in lower for k in ("observ", "watch behavior", "study behavior"))
            else "social"
        )
        default_actor_kind = "humanoid"
        laws = ["bounded_rationality", "social_signaling", "resource_constraints"]

    if is_fictional:
        simulation_mode = "fictional"
        if "dragon" in lower:
            default_actor_kind = "bird"
        elif any(k in lower for k in ("wizard", "mage", "character", "hero")):
            default_actor_kind = "humanoid"
        elif default_actor_kind == "drone":
            default_actor_kind = "crystal"
        laws = [
            "internal_world_consistency",
            "conservation_of_mana_or_energy",
            "emergent_narrative_causality",
        ]

    if "observ" in lower and simulation_mode in ("social", "biological"):
        simulation_mode = "observational"

    composed_systems: list[str] = []
    if is_cosmic or any(k in lower for k in ("orbit", "gravity", "gravitat", "planet")):
        composed_systems.append("gravity_orbital")
    if is_quantum_atomic or any(k in lower for k in ("charge", "ion", "coulomb", "electron")):
        composed_systems.append("electrostatics")
    if is_chemistry or any(k in lower for k in ("reaction", "molecule", "thermal", "gas", "ash")):
        composed_systems.append("kinetics_thermodynamics")
    if is_ecological or any(k in lower for k in ("crop", "farm", "harvest", "predator", "prey")):
        composed_systems.append("ecology_trophic")
    if is_cellular or any(k in lower for k in ("virus", "plague", "epidemic", "infect", "disease")):
        composed_systems.append("contagion")
    if is_humanoid or is_historical or any(
        k in lower for k in ("crowd", "town", "city", "colony", "faction", "trust", "rumor")
    ):
        composed_systems.append("social_trust")
    if is_economic or is_historical or any(
        k in lower for k in ("trade", "supply", "grain", "ration", "convoy", "warehouse")
    ):
        composed_systems.append("logistics_economy")
    composed_systems.append("scalar_field")
    active_systems = list(dict.fromkeys(composed_systems))

    return {
        "biome": biome,
        "ground_style": ground_style,
        "terrain_shape": terrain_shape,
        "scale": scale,
        "simulation_mode": simulation_mode,
        "active_systems": active_systems,
        "laws": laws,
        "default_actor_kind": default_actor_kind,
    }


def resolve_active_systems(
    *,
    mode: str,
    scale: str,
    laws: list[str] | None = None,
    explicit_systems: list[str] | None = None,
) -> list[str]:
    """Resolve an observation lens (explicit solvers or defaults derived from mode/scale/laws)."""
    valid_set = set(VALID_SYSTEMS)
    if explicit_systems is not None:
        resolved: list[str] = []
        for s in explicit_systems:
            norm = str(s or "").strip().lower().replace("-", "_").replace(" ", "_")
            if norm in valid_set and norm not in resolved:
                resolved.append(norm)
        return resolved

    systems: list[str] = []
    law_blob = " ".join(laws or []).lower()
    if scale in ("cosmic", "planetary") or "orbital" in law_blob or "grav" in law_blob:
        systems.append("gravity_orbital")
    if mode == "chemistry":
        systems.append("kinetics_thermodynamics")
    if scale in ("quantum", "atomic", "molecular") or "coulomb" in law_blob:
        systems.append("electrostatics")
    if mode in ("ecological", "biological") or any(
        k in law_blob for k in ("trophic", "forag", "prey", "predator", "harvest", "food")
    ):
        systems.append("ecology_trophic")
    if mode == "biological" or any(
        k in law_blob for k in ("contag", "infect", "pathogen", "epidemic", "plague")
    ):
        systems.append("contagion")
    if mode in ("social", "historical", "economic", "observational") or any(
        k in law_blob for k in ("trust", "rumor", "diplom", "social", "faction")
    ):
        systems.append("social_trust")
    if mode in ("historical", "economic") or any(
        k in law_blob for k in ("supply", "trade", "logistics", "tariff", "market")
    ):
        systems.append("logistics_economy")
    systems.append("scalar_field")
    return list(dict.fromkeys(systems))


def infer_biome_from_goal(goal: str) -> BiomeKind:
    """Infer a sensible default 3D environment biome from freeform simulation prompt text."""
    lower = (goal or "").lower()
    if any(k in lower for k in ("island", "atoll", "castaway", "archipelago", "shoreline", "cove")):
        return "island"
    if any(k in lower for k in ("forest", "eco", "predator", "prey", "bio", "habit", "epidemic")):
        return "ecosystem"
    if any(k in lower for k in ("city", "urban", "traffic", "road", "transit", "crowd")):
        return "urban_grid"
    if any(k in lower for k in ("cyber", "network", "ddos", "firewall", "attack", "packet")):
        return "cyber_network"
    if any(
        k in lower
        for k in (
            "canyon",
            "desert",
            "crater",
            "battle",
            "village",
            "ocean",
            "reef",
            "terrain",
            "campus",
        )
    ):
        return "custom"
    if any(k in lower for k in ("space", "orbit", "mars", "planet", "rover", "satellite")):
        return "orbital_space"
    if any(
        k in lower
        for k in (
            "warehouse",
            "factory",
            "robot",
            "logistics",
            "drone",
            "fulfill",
            "hospital",
            "clinic",
        )
    ):
        return "warehouse_swarm"
    return "research_lab"


def infer_ground_profile(goal: str, biome: BiomeKind) -> tuple[GroundStyle, TerrainShape]:
    """Infer cohesive ground surface style and footprint shape for any simulation domain."""
    lower = (goal or "").lower()
    has_rect_hint = any(
        k in lower
        for k in (
            "room",
            "building",
            "floor",
            "warehouse",
            "factory",
            "hospital",
            "wing",
            "campus",
            "street",
            "grid",
            "city",
            "intersection",
            "battlefield",
            "field",
            "compound",
            "rectangular",
            "hall",
            "facility",
        )
    )
    dims = extract_goal_dimensions(goal)
    asym_rect = bool(dims and abs(dims[0] - dims[1]) / max(dims[0], dims[1], 1.0) > 0.15)

    if biome == "island" or any(k in lower for k in ("island", "atoll", "castaway")):
        return "ocean_island", "circle"
    if any(k in lower for k in ("ocean", "reef", "marine", "underwater", "sea ", "lake")):
        return "water_basin", "rectangle" if (has_rect_hint or asym_rect) else "circle"
    if biome == "orbital_space":
        return "space_void", "circle"
    if biome == "urban_grid":
        return "urban_pavement", "rectangle"
    if biome in ("warehouse_swarm", "cyber_network") or has_rect_hint:
        return "grid_floor", "rectangle" if (has_rect_hint or asym_rect) else "rounded_rect"
    return "terrain", "rectangle" if asym_rect else "circle"
