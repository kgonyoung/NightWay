#pragma once
#include <algorithm>
#include <cmath>

namespace nightway {
inline double geoDistance(double lat1,double lng1,double lat2,double lng2) {
    constexpr double radians=3.14159265358979323846/180.;
    const double a=std::pow(std::sin((lat2-lat1)*radians/2),2)
        +std::cos(lat1*radians)*std::cos(lat2*radians)*std::pow(std::sin((lng2-lng1)*radians/2),2);
    const double bounded=std::clamp(a,0.,1.);
    return 6371.*2*std::atan2(std::sqrt(bounded),std::sqrt(1-bounded));
}
}
