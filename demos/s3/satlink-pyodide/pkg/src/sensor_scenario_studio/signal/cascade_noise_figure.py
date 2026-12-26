"""Friis Multi-Stage RF Receiver Cascade Noise Figure, Gain & Input IP3 (IIP3).

Synthetic, unclassified, educational RF front-end cascade analyzer computing
total power gain, Friis cascade noise figure ``F_tot = F1 + (F2-1)/G1 + ...``,
and cascaded Input-Referred Third-Order Intercept Point (IIP3).
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class RfStage:
    """Single RF receiver chain stage (LNA, filter, mixer, IF amp)."""

    name: str
    gain_db: float
    noise_figure_db: float
    iip3_dbm: float


@dataclass(frozen=True)
class CascadeResult:
    """Cascaded RF receiver gain, noise figure, and linearity (IIP3)."""

    total_gain_db: float
    cascade_noise_figure_db: float
    cascade_iip3_dbm: float
    cascade_oip3_dbm: float


def compute_rf_cascade(stages: list[RfStage]) -> CascadeResult:
    """Evaluate Friis noise figure and cascaded IIP3 across an RF receiver chain."""
    if not stages:
        raise ValueError("stages must be non-empty")

    cum_gain_lin = 1.0
    f_tot = 0.0
    inv_iip3_sum = 0.0

    for idx, st in enumerate(stages):
        g_lin = 10.0 ** (st.gain_db / 10.0)
        f_lin = 10.0 ** (st.noise_figure_db / 10.0)
        iip3_mw = 10.0 ** (st.iip3_dbm / 10.0)

        if idx == 0:
            f_tot = f_lin
        else:
            f_tot += (f_lin - 1.0) / cum_gain_lin

        inv_iip3_sum += cum_gain_lin / iip3_mw
        cum_gain_lin *= g_lin

    tot_gain_db = 10.0 * math.log10(cum_gain_lin)
    nf_db = 10.0 * math.log10(f_tot)
    iip3_dbm = 10.0 * math.log10(1.0 / inv_iip3_sum)
    return CascadeResult(
        total_gain_db=tot_gain_db,
        cascade_noise_figure_db=nf_db,
        cascade_iip3_dbm=iip3_dbm,
        cascade_oip3_dbm=iip3_dbm + tot_gain_db,
    )
