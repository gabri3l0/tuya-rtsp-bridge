"""Regional endpoints from the pinned Go browser-client implementation."""

REGIONS = {
    "eu-central": {
        "host": "protect-eu.ismartlife.me",
        "description": "Central Europe",
        "continent": "EU",
    },
    "eu-east": {
        "host": "protect-we.ismartlife.me",
        "description": "East Europe",
        "continent": "EU",
    },
    "us-west": {
        "host": "protect-us.ismartlife.me",
        "description": "West America",
        "continent": "AZ",
    },
    "us-east": {
        "host": "protect-ue.ismartlife.me",
        "description": "East America",
        "continent": "AZ",
    },
    "china": {
        "host": "protect.ismartlife.me",
        "description": "China",
        "continent": "AY",
    },
    "india": {
        "host": "protect-in.ismartlife.me",
        "description": "India",
        "continent": "IN",
    },
}


def get_region(name: str) -> dict:
    try:
        return REGIONS[name].copy()
    except KeyError:
        raise ValueError(
            "Unknown Tuya region. Use auth show-regions to list regions."
        ) from None
