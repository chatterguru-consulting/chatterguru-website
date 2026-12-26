"""Atmospheric and weather physics island for RF propagation and vehicle dynamics.

Implements unclassified engineering approximations of international standards (ITU-R P.838 / ITU-R P.676 / ITU-R P.840):
1. Frequency- and polarization-dependent rain specific attenuation gamma_R = k * R^alpha (dB/km) (engineering approximation of ITU-R P.838).
2. Atmospheric gas specific attenuation (oxygen and water vapor) across radar bands (0.1-100 GHz) (continuous engineering approximation of ITU-R P.676).
3. Fog and cloud droplet specific attenuation (Rayleigh scattering per ITU-R P.840).
4. Weather field state (temperature, pressure, humidity, rain rate, fog, 3D wind and gust fields).
5. Coupled two-way radar power transmittance and RF link budget attenuation.
6. Note: This module models RF power *attenuation* and link budget loss; synthesized coherent hydrometeor/chaff backscatter clutter is separately modeled in distributed_volume_clutter.py (PR #994).
7. Deterministic offline execution, non-finite input rejection, and SHA-256 content digest binding.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math

import numpy as np

SCHEMA_WEATHER = "weather-atmosphere-physics-v1"
STANDARD_SEA_LEVEL_PRESSURE_HPA = 1013.25
STANDARD_SEA_LEVEL_TEMP_C = 15.0


@dataclass(frozen=True)
class WeatherField:
    """Atmospheric and weather environmental field parameters at a location or scene."""

    temperature_c: float = 15.0
    pressure_hpa: float = 1013.25
    relative_humidity_pct: float = 60.0
    rain_rate_mm_per_hr: float = 0.0
    fog_water_density_g_m3: float = 0.0
    wind_vector_mps: tuple[float, float, float] = (0.0, 0.0, 0.0)
    gust_variance_mps: float = 0.0

    def __post_init__(self) -> None:
        if not -80.0 <= self.temperature_c <= 70.0:
            raise ValueError("temperature_c must be in [-80, 70] C")
        if not 200.0 <= self.pressure_hpa <= 1200.0:
            raise ValueError("pressure_hpa must be in [200, 1200] hPa")
        if not 0.0 <= self.relative_humidity_pct <= 100.0:
            raise ValueError("relative_humidity_pct must be in [0, 100] %")
        if self.rain_rate_mm_per_hr < 0.0 or self.rain_rate_mm_per_hr > 500.0:
            raise ValueError("rain_rate_mm_per_hr must be non-negative and <= 500 mm/hr")
        if self.fog_water_density_g_m3 < 0.0 or self.fog_water_density_g_m3 > 10.0:
            raise ValueError("fog_water_density_g_m3 must be non-negative and <= 10 g/m^3")
        if len(self.wind_vector_mps) != 3 or any(not math.isfinite(w) for w in self.wind_vector_mps):
            raise ValueError("wind_vector_mps must contain 3 finite numbers")
        if self.gust_variance_mps < 0.0:
            raise ValueError("gust_variance_mps must be non-negative")


@dataclass(frozen=True)
class WeatherAttenuationResult:
    """Calculated path attenuation and two-way transmittance through atmospheric weather."""

    frequency_hz: float
    polarization: str
    range_m: float
    rain_specific_attenuation_db_per_km: float
    gas_specific_attenuation_db_per_km: float
    fog_specific_attenuation_db_per_km: float
    total_specific_attenuation_db_per_km: float
    one_way_attenuation_db: float
    two_way_attenuation_db: float
    linear_power_transmittance_two_way: float
    content_digest: str = field(init=False)

    def __post_init__(self) -> None:
        if not 1e7 <= self.frequency_hz <= 1e11:
            raise ValueError("frequency_hz must be in [10 MHz, 100 GHz]")
        if self.polarization not in ("H", "V", "HH", "VV", "HV", "VH"):
            raise ValueError(f"unsupported polarization {self.polarization}")
        if self.range_m < 0.0 or not math.isfinite(self.range_m):
            raise ValueError("range_m must be non-negative and finite")

        payload = dict(
            schema=SCHEMA_WEATHER,
            frequency_hz=float(self.frequency_hz),
            polarization=self.polarization,
            range_m=float(self.range_m),
            rain_specific_db_km=float(self.rain_specific_attenuation_db_per_km),
            gas_specific_db_km=float(self.gas_specific_attenuation_db_per_km),
            fog_specific_db_km=float(self.fog_specific_attenuation_db_per_km),
            total_specific_db_km=float(self.total_specific_attenuation_db_per_km),
            one_way_db=float(self.one_way_attenuation_db),
            two_way_db=float(self.two_way_attenuation_db),
            linear_transmittance=float(self.linear_power_transmittance_two_way),
        )
        digest_val = sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        ).hexdigest()
        object.__setattr__(self, "content_digest", digest_val)

    def summary_dict(self) -> dict:
        """Return operator-consumable summary."""
        return dict(
            schema=SCHEMA_WEATHER,
            content_digest=self.content_digest,
            frequency_ghz=self.frequency_hz / 1e9,
            polarization=self.polarization,
            range_km=self.range_m / 1000.0,
            two_way_attenuation_db=self.two_way_attenuation_db,
            transmittance_pct=self.linear_power_transmittance_two_way * 100.0,
        )


# ITU-R P.838-3 regression coefficients: (a_j, b_j, c_j, m, c) for log10(k) and alpha.
_P838_KH = ((-5.33980, -0.35351, -0.23789, -0.94158), (-0.10008, 1.26970, 0.86036, 0.64552),
            (1.13098, 0.45400, 0.15354, 0.16817), -0.18961, 0.71147)
_P838_AH = ((-0.14318, 0.29591, 0.32177, -5.37610, 16.1721), (1.82442, 0.77564, 0.63773, -0.96230, -3.29980),
            (-0.55187, 0.19822, 0.13164, 1.47828, 3.43990), 0.67849, -1.95537)
_P838_KV = ((-3.80595, -3.44965, -0.39902, 0.50167), (0.56934, -0.22911, 0.73042, 1.07319),
            (0.81061, 0.51059, 0.11899, 0.27195), -0.16398, 0.63297)
_P838_AV = ((-0.07771, 0.56727, -0.20238, -48.2991, 48.5833), (2.33840, 0.95545, 1.14520, 0.791669, 0.791459),
            (-0.76284, 0.54039, 0.26809, 0.116226, 0.116479), -0.053739, 0.83433)


def _p838_fit(coef: tuple, f_ghz: float) -> float:
    a, b, c, m, k = coef
    x = math.log10(f_ghz)
    return sum(aj * math.exp(-(((x - bj) / cj) ** 2)) for aj, bj, cj in zip(a, b, c)) + m * x + k


def _itu_rain_coefficients(f_ghz: float, pol: str) -> tuple[float, float]:
    """ITU-R P.838-3 power-law coefficients (k, alpha) from the recommendation's regression.

    Reproduces the published table (for example kH = 0.01217, alphaH = 1.2571 at 10 GHz).
    The regression is defined for 1-1000 GHz; below 1 GHz the 1 GHz values are used.
    For HV/VH (45-degree) polarization, k = (kH + kV) / 2 and
    alpha = (kH alphaH + kV alphaV) / (2 k), as in P.838-3 eqs. (4)-(5).
    This is the one home for rain coefficients in the repository.
    """
    f = max(float(f_ghz), 1.0)
    k_h, a_h = 10.0 ** _p838_fit(_P838_KH, f), _p838_fit(_P838_AH, f)
    if pol in ("H", "HH"):
        return k_h, a_h
    k_v, a_v = 10.0 ** _p838_fit(_P838_KV, f), _p838_fit(_P838_AV, f)
    if pol in ("V", "VV"):
        return k_v, a_v
    k = 0.5 * (k_h + k_v)
    return k, (k_h * a_h + k_v * a_v) / (2.0 * k)


def rain_coefficients_p838(frequency_hz: float, elevation_deg: float, tilt_deg: float) -> tuple[float, float]:
    """ITU-R P.838-3 eqs. (4)-(5): (k, alpha) for any path elevation and polarization tilt.

    k = [kH + kV + (kH - kV) cos^2(el) cos(2 tau)] / 2 and
    alpha = [kH aH + kV aV + (kH aH - kV aV) cos^2(el) cos(2 tau)] / (2 k), with tau the polarization tilt
    from the horizontal (0 for horizontal, 90 for vertical, 45 for circular). The regression is defined for
    1-1000 GHz; frequencies outside raise ``ValueError``. Used by the P.618 slant-path rain method.
    """
    f_ghz = float(frequency_hz) / 1e9
    for name, value in (("frequency_hz", f_ghz), ("elevation_deg", elevation_deg), ("tilt_deg", tilt_deg)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
    if not 1.0 <= f_ghz <= 1000.0:
        raise ValueError("frequency_hz must be in [1, 1000] GHz for the P.838-3 regression")
    k_h, a_h = 10.0 ** _p838_fit(_P838_KH, f_ghz), _p838_fit(_P838_AH, f_ghz)
    k_v, a_v = 10.0 ** _p838_fit(_P838_KV, f_ghz), _p838_fit(_P838_AV, f_ghz)
    c = math.cos(math.radians(elevation_deg)) ** 2 * math.cos(math.radians(2.0 * tilt_deg))
    k = 0.5 * (k_h + k_v + (k_h - k_v) * c)
    alpha = (k_h * a_h + k_v * a_v + (k_h * a_h - k_v * a_v) * c) / (2.0 * k)
    return k, alpha


def rain_specific_attenuation_db_per_km(
    frequency_hz: float,
    rain_rate_mm_per_hr: float,
    polarization: str = "H",
) -> float:
    """Calculate rain specific attenuation gamma_R (dB/km) per ITU-R P.838.

    gamma_R = k * (R ^ alpha)
    """
    if rain_rate_mm_per_hr <= 0.0:
        return 0.0
    f_ghz = frequency_hz / 1e9
    if f_ghz < 0.1 or f_ghz > 100.0:
        raise ValueError("frequency_hz must be in [0.1, 100] GHz for ITU rain model")

    k, alpha = _itu_rain_coefficients(f_ghz, polarization)
    return float(k * (rain_rate_mm_per_hr**alpha))


def _p676_oxygen_sea_level_db_per_km(f_ghz: float) -> float:
    """Dry-air (oxygen) attenuation at sea level, 15 C, from the ITU-R P.676 Annex 2 fits."""

    def low(f: float) -> float:  # valid below 57 GHz
        return (7.19e-3 + 6.09 / (f * f + 0.227) + 4.81 / ((f - 57.0) ** 2 + 1.50)) * f * f * 1.0e-3

    def high(f: float) -> float:  # valid from 63 to 350 GHz
        return (
            3.79e-7 * f + 0.265 / ((f - 63.0) ** 2 + 1.59) + 0.028 / ((f - 118.0) ** 2 + 1.47)
        ) * (f + 198.0) ** 2 * 1.0e-3

    if f_ghz < 57.0:
        return low(f_ghz)
    if f_ghz > 63.0:
        return high(f_ghz)
    # Inside the 60 GHz complex the fits do not apply. Use the quadratic through the
    # fit values at 57 and 63 GHz and the ITU sea-level peak of ~14.9 dB/km at 60 GHz.
    a, b, peak = low(57.0), high(63.0), 14.9
    u = (f_ghz - 60.0) / 3.0
    return peak + 0.5 * (b - a) * u + (0.5 * (a + b) - peak) * u * u


def gaseous_specific_attenuation_p676_db_per_km(
    frequency_hz: float,
    pressure_hpa: float | np.ndarray,
    temperature_k: float | np.ndarray,
    water_vapor_density_g_m3: float | np.ndarray,
) -> np.ndarray:
    """Oxygen plus water-vapour specific attenuation (dB/km), ITU-R P.676 Annex 2 style.

    Sea-level fits for 1-350 GHz (22.2, 183.3 and 325.4 GHz water lines), scaled with
    height as ``rp^2 rt^2`` for oxygen and ``rp rt^2.5`` for water vapour (an educational
    scaling; water density already carries most of the height dependence). Reference
    values at sea level, 15 C, 7.5 g/m^3: ~0.014 dB/km at 10 GHz, ~0.19 at 22.2 GHz,
    ~14.9 at 60 GHz and ~0.48 at 94 GHz. This is the one home for gaseous absorption;
    ``signal/weather_attenuation_path`` and ``environment/sensor_aware_sky`` use it.
    """
    f = float(frequency_hz) * 1.0e-9
    if f <= 0.0 or f > 350.0:
        raise ValueError("frequency_hz must be in (0, 350] GHz for the P.676 fit")
    rp = np.asarray(pressure_hpa, dtype=float) / 1013.25
    rt = 288.15 / np.asarray(temperature_k, dtype=float)
    rho = np.asarray(water_vapor_density_g_m3, dtype=float)
    gamma_o = _p676_oxygen_sea_level_db_per_km(f) * rp**2 * rt**2
    gamma_w = (
        0.050 + 0.0021 * rho + 3.6 / ((f - 22.2) ** 2 + 8.5)
        + 10.6 / ((f - 183.3) ** 2 + 9.0) + 8.9 / ((f - 325.4) ** 2 + 26.3)
    ) * f * f * rho * 1.0e-4 * rp * rt**2.5
    return np.maximum(gamma_o + gamma_w, 0.0)


def liquid_water_attenuation_coefficient(
    frequency_hz: float,
    temperature_k: float | np.ndarray,
) -> np.ndarray:
    """Cloud/fog specific attenuation coefficient K_l in (dB/km)/(g/m^3), ITU-R P.840.

    Rayleigh approximation with the Liebe double-Debye permittivity of liquid water:
    ~0.06 at 10 GHz and ~0.53 at 30 GHz for 15 C water. Valid for droplets much smaller
    than the wavelength (fog and cloud, not rain).
    """
    f = float(frequency_hz) * 1.0e-9
    if f <= 0.0:
        raise ValueError("frequency_hz must be positive")
    theta = 300.0 / np.asarray(temperature_k, dtype=float)
    eps0 = 77.66 + 103.3 * (theta - 1.0)
    eps1 = 0.0671 * eps0
    eps2 = 3.52
    fp = 20.20 - 146.0 * (theta - 1.0) + 316.0 * (theta - 1.0) ** 2
    fs = 39.8 * fp
    eps_im = f * (eps0 - eps1) / (fp * (1.0 + (f / fp) ** 2)) + f * (eps1 - eps2) / (fs * (1.0 + (f / fs) ** 2))
    eps_re = (eps0 - eps1) / (1.0 + (f / fp) ** 2) + (eps1 - eps2) / (1.0 + (f / fs) ** 2) + eps2
    eta = (2.0 + eps_re) / eps_im
    return 0.819 * f / (eps_im * (1.0 + eta * eta))


def atmospheric_gas_specific_attenuation_db_per_km(
    frequency_hz: float,
    temperature_c: float = STANDARD_SEA_LEVEL_TEMP_C,
    pressure_hpa: float = STANDARD_SEA_LEVEL_PRESSURE_HPA,
    relative_humidity_pct: float = 60.0,
) -> float:
    """Oxygen and water-vapour specific attenuation gamma_g (dB/km), ITU-R P.676 Annex 2.

    Wraps :func:`gaseous_specific_attenuation_p676_db_per_km` for surface weather given as
    temperature, pressure and relative humidity.
    """
    f_ghz = frequency_hz / 1e9
    if f_ghz < 0.1 or f_ghz > 100.0:
        raise ValueError("frequency_hz must be in [0.1, 100] GHz")
    t_kelvin = temperature_c + 273.15
    sat_vapor_pressure_hpa = 6.1121 * math.exp((18.678 - temperature_c / 234.5) * temperature_c / (257.14 + temperature_c))
    rho_vapor = 216.7 * sat_vapor_pressure_hpa * (relative_humidity_pct / 100.0) / t_kelvin
    return float(gaseous_specific_attenuation_p676_db_per_km(frequency_hz, pressure_hpa, t_kelvin, rho_vapor))


def fog_cloud_specific_attenuation_db_per_km(
    frequency_hz: float,
    fog_water_density_g_m3: float,
    temperature_c: float = 15.0,
) -> float:
    """Fog and cloud specific attenuation gamma_c = K_l * M (dB/km), ITU-R P.840."""
    if fog_water_density_g_m3 <= 0.0:
        return 0.0
    k_l = liquid_water_attenuation_coefficient(frequency_hz, temperature_c + 273.15)
    return float(k_l * fog_water_density_g_m3)


def evaluate_weather_rf_attenuation(
    weather: WeatherField,
    range_m: float,
    frequency_hz: float,
    polarization: str = "H",
) -> WeatherAttenuationResult:
    """Compute total atmospheric weather attenuation and 2-way power transmittance."""
    if range_m < 0.0:
        raise ValueError("range_m cannot be negative")

    gamma_rain = rain_specific_attenuation_db_per_km(
        frequency_hz=frequency_hz,
        rain_rate_mm_per_hr=weather.rain_rate_mm_per_hr,
        polarization=polarization,
    )
    gamma_gas = atmospheric_gas_specific_attenuation_db_per_km(
        frequency_hz=frequency_hz,
        temperature_c=weather.temperature_c,
        pressure_hpa=weather.pressure_hpa,
        relative_humidity_pct=weather.relative_humidity_pct,
    )
    gamma_fog = fog_cloud_specific_attenuation_db_per_km(
        frequency_hz=frequency_hz,
        fog_water_density_g_m3=weather.fog_water_density_g_m3,
        temperature_c=weather.temperature_c,
    )

    gamma_total = gamma_rain + gamma_gas + gamma_fog
    range_km = range_m / 1000.0

    one_way_db = gamma_total * range_km
    two_way_db = 2.0 * one_way_db
    # Linear power transmittance T = 10^(-two_way_db / 10)
    transmittance = 10.0 ** (-two_way_db / 10.0) if two_way_db < 150.0 else 0.0

    return WeatherAttenuationResult(
        frequency_hz=float(frequency_hz),
        polarization=polarization,
        range_m=float(range_m),
        rain_specific_attenuation_db_per_km=gamma_rain,
        gas_specific_attenuation_db_per_km=gamma_gas,
        fog_specific_attenuation_db_per_km=gamma_fog,
        total_specific_attenuation_db_per_km=gamma_total,
        one_way_attenuation_db=one_way_db,
        two_way_attenuation_db=two_way_db,
        linear_power_transmittance_two_way=float(transmittance),
    )
