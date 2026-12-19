#pragma once
#include <nlohmann/json.hpp>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>

// Reject lossy JSON conversions before modifying the graph.
namespace nightway::data {
using json = nlohmann::json;
inline std::string text(const json& value, const std::string& field) {
    if (!value.is_string()) throw std::invalid_argument(field + " must be a string");
    const auto result = value.get<std::string>();
    if (result.find_first_not_of(" \t\r\n") == std::string::npos)
        throw std::invalid_argument(field + " must not be empty");
    return result;
}
inline int count(const json& value, const std::string& field) {
    if (!value.is_number_integer() || (value.is_number_unsigned()
        ? value.get<unsigned long long>() > static_cast<unsigned long long>(std::numeric_limits<int>::max())
        : value.get<long long>() < 0 || value.get<long long>() > std::numeric_limits<int>::max()))
        throw std::invalid_argument(field + " must be a nonnegative int");
    return value.get<int>();
}
inline double coordinate(const json& value, double bound, const std::string& field) {
    if (!value.is_number()) throw std::invalid_argument(field + " must be numeric");
    const auto result = value.get<double>();
    if (!std::isfinite(result) || std::abs(result) > bound)
        throw std::invalid_argument(field + " is out of range");
    return result;
}
inline const json& array(const json& value, const std::string& field) {
    if (!value.is_array()) throw std::invalid_argument(field + " must be an array");
    return value;
}
} // namespace nightway::data
