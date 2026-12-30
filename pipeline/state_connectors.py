"""The state legislatures that have a data connection, by postal code.

Adding a state: write pipeline/state_<st>.py (see state_md.py and state_va.py for the parts each
connection provides), add it here, then set its status in states.yml.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state_ct  # noqa: E402
import state_md  # noqa: E402
import state_dc  # noqa: E402
import state_de  # noqa: E402
import state_fl  # noqa: E402
import state_ga  # noqa: E402
import state_nc  # noqa: E402
import state_nh  # noqa: E402
import state_nj  # noqa: E402
import state_ny  # noqa: E402
import state_oh  # noqa: E402
import state_pa  # noqa: E402
import state_ri  # noqa: E402
import state_ma  # noqa: E402
import state_me  # noqa: E402
import state_ky  # noqa: E402
import state_sc  # noqa: E402
import state_va  # noqa: E402
import state_vt  # noqa: E402
import state_wv  # noqa: E402

CONNECTORS = {"MD": state_md, "VA": state_va, "DC": state_dc, "DE": state_de, "NJ": state_nj, "PA": state_pa, "NY": state_ny,
              "NC": state_nc, "SC": state_sc, "GA": state_ga, "FL": state_fl, "CT": state_ct, "RI": state_ri, "MA": state_ma,
              "ME": state_me, "VT": state_vt, "NH": state_nh, "WV": state_wv, "OH": state_oh, "KY": state_ky}
