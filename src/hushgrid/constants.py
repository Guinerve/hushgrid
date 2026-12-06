"""Unit conversions and published factors, each with its source and context.

Every factor here is a public figure. The docstrings and ``SOURCES`` say where it comes from
and how far it can be stretched.
"""

from __future__ import annotations

#: Litres per US gallon (exact by definition).
L_PER_GAL = 3.785411784

#: Average capacity of one 16-truck fuel convoy in the AEPI casualty-factor model, in US gallons.
CONVOY_GAL = 97_818.0

#: AEPI casualty factors per fuel convoy, FY2007 only (killed and wounded in action).
AEPI_CASUALTIES_PER_FUEL_CONVOY_FY2007 = {"Iraq": 0.026, "Afghanistan": 0.042}

#: Range of fully burdened fuel cost estimates quoted by the Army in 2010, US$ per gallon.
FBCF_USD_PER_GAL_RANGE = (20.0, 1000.0)

AEPI_CAVEAT = (
    "AEPI casualty factors are for FY2007 only, for fuel convoys in Iraq (0.026 per convoy) and "
    "Afghanistan (0.042 per convoy), with a 16-truck convoy of 97,818 gallons. They describe one "
    "year in two theatres. They are not a forecast for any other place or time."
)

SOURCES = {
    "convoy": (
        "Eady, Siegel, Bell, Dicke, 'Sustain the Mission Project: Casualty Factors for Fuel and "
        "Water Resupply Convoys', AEPI Final Technical Report, 17 Sep 2009. "
        "https://web.archive.org/web/2013id_/http://www.aepi.army.mil/docs/whatsnew/"
        "SMP_Casualty_Cost_Factors_Final1-09.pdf"
    ),
    "fbcf": (
        "Army.mil, 'Saving energy saves lives says new Army exec' (2010), search summary only: "
        "https://www.army.mil/article/46504"
    ),
    "tqg_curve": (
        "Headley, Schenkman, Rosewater, 'Discrete Logic vs Optimized Dispatch for Energy Storage "
        "in a Microgrid', SAND2019-13719C, Fig. 1. https://www.osti.gov/servlets/purl/1643251"
    ),
}
