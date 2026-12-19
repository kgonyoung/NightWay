#pragma once
#include "fare.h"

namespace nightway {
inline constexpr int MAX_BIKE_RIDE_MINUTES = 60;
inline constexpr int BIKE_RENTAL_FARE = 1000;
inline constexpr int EXTENDED_BIKE_RIDE_MINUTES = 120;
inline constexpr int EXTENDED_BIKE_RENTAL_FARE = 2000;
inline constexpr int BIKE_HANDLING_MINUTES = 1;
struct MobilityState {
    std::string activeBusRoute;
    bool bikeRented = false;
    int bikeRideTime = 0;
};
// Return the bicycle before walking, boarding or completing a trip.
inline bool transitionMobility(const TransportGraph& graph, const std::string& from,
                               const MobilityState& current, const Edge& edge,
                               MobilityState& next, FareTransition& fare) {
    next = current;
    const Node* station = graph.getNode(from);
    int ticketDifference = 0;
    switch (edge.bikeAction) {
        case BikeAction::RENT:
            if (current.bikeRented || !station || !station->bikeStation
                || station->availableBikes <= 0) return false;
            next.bikeRented = true;
            next.bikeRideTime = 0;
            break;
        case BikeAction::RIDE: {
            const int limit = graph.getBikeDataInfo().extendedTickets
                ? EXTENDED_BIKE_RIDE_MINUTES : MAX_BIKE_RIDE_MINUTES;
            if (!current.bikeRented
                || edge.time > limit - current.bikeRideTime) return false;
            next.bikeRideTime += edge.time;
            if (current.bikeRideTime <= MAX_BIKE_RIDE_MINUTES && next.bikeRideTime > MAX_BIKE_RIDE_MINUTES)
                ticketDifference = EXTENDED_BIKE_RENTAL_FARE - BIKE_RENTAL_FARE;
            break;
        }
        case BikeAction::RETURN:
            if (!current.bikeRented || !station || !station->bikeStation
                || !station->bikeReturnAllowed) return false;
            next.bikeRented = false;
            next.bikeRideTime = 0;
            break;
        case BikeAction::NONE:
            if (current.bikeRented) return false;
            break;
    }
    fare = transitionFare(current.activeBusRoute, edge);
    fare.chargedCost += ticketDifference;
    next.activeBusRoute = fare.activeBusRoute;
    return true;
}
}
