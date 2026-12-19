#include "taxi.h"
#include <cmath>
#include <algorithm>

int calcTaxiFare(double distKm, bool fromGoyang) {
    const double additionalMeters = std::max(0.0, distKm * 1000.0 - 1600.0);
    // Peak overnight Seoul fare and Goyang's 30% overnight fare, before out-of-city charges.
    const int distanceUnits = static_cast<int>(std::floor(additionalMeters / 131.0));
    return fromGoyang ? 6240 + distanceUnits * 130 : 6700 + distanceUnits * 140;
}

int calcTaxiTime(double distKm) {
    // Distance-only fallback at an assumed average speed of 30 km/h.
    return std::max(5, static_cast<int>(std::ceil(distKm * 2.0)));
}
