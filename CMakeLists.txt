cmake_minimum_required(VERSION 3.16)

project(NightWay LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(nlohmann_json 3.12.0 QUIET)
if(NOT nlohmann_json_FOUND)
    # The repository ships a single-header copy so a Windows/native build can
    # work without a package manager or network access. Keep the namespaced
    # target used below even when the system package is unavailable.
    add_library(nightway_nlohmann_json INTERFACE)
    target_include_directories(nightway_nlohmann_json INTERFACE
        ${CMAKE_CURRENT_SOURCE_DIR}/third_party
    )
    add_library(nlohmann_json::nlohmann_json ALIAS nightway_nlohmann_json)
endif()

add_library(nightway_warnings INTERFACE)
if(MSVC)
    target_compile_options(nightway_warnings INTERFACE /W4 /permissive-)
elseif(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(nightway_warnings INTERFACE -Wall -Wextra -Wpedantic)
endif()

add_executable(nightway
    main.cpp
    src/graph.cpp
    src/dijkstra.cpp
    src/astar.cpp
    src/Loader.cpp
    src/taxi.cpp
    src/route_graph.cpp
)

target_include_directories(nightway PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${CMAKE_CURRENT_SOURCE_DIR}/third_party
)
target_link_libraries(nightway PRIVATE
    nlohmann_json::nlohmann_json
    nightway_warnings
)
if(MINGW)
    target_link_options(nightway PRIVATE -static)
endif()

enable_testing()

add_executable(test_timetable test/test_timetable.cpp src/graph.cpp)
target_link_libraries(test_timetable PRIVATE nlohmann_json::nlohmann_json nightway_warnings)
add_test(NAME test_timetable COMMAND test_timetable)

add_executable(test_alt test/test_alt.cpp src/graph.cpp)
target_link_libraries(test_alt PRIVATE nightway_warnings)
add_test(NAME test_alt COMMAND test_alt)

add_executable(nightway_benchmark benchmark.cpp src/graph.cpp src/Loader.cpp src/taxi.cpp src/route_graph.cpp)
target_link_libraries(nightway_benchmark PRIVATE nlohmann_json::nlohmann_json nightway_warnings)

add_executable(test_benchmark test/test_benchmark.cpp src/graph.cpp)
target_link_libraries(test_benchmark PRIVATE nightway_warnings)
add_test(NAME test_benchmark COMMAND test_benchmark)

add_executable(test_heuristic_cache test/test_heuristic_cache.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp)
target_link_libraries(test_heuristic_cache PRIVATE nightway_warnings)
add_test(NAME test_heuristic_cache COMMAND test_heuristic_cache)

add_executable(test_loader_validation test/test_loader_validation.cpp src/graph.cpp src/Loader.cpp src/taxi.cpp)
target_link_libraries(test_loader_validation PRIVATE nlohmann_json::nlohmann_json nightway_warnings)
add_test(NAME test_loader_validation COMMAND test_loader_validation)

add_executable(test_mobility test/test_mobility.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp)
target_link_libraries(test_mobility PRIVATE nightway_warnings)
add_test(NAME test_mobility COMMAND test_mobility)

add_executable(test_pareto test/test_pareto.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp)
target_link_libraries(test_pareto PRIVATE nightway_warnings)
add_test(NAME test_pareto COMMAND test_pareto)

add_executable(test_bike_loader test/test_bike_loader.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp src/Loader.cpp src/taxi.cpp)
target_link_libraries(test_bike_loader PRIVATE nlohmann_json::nlohmann_json nightway_warnings)
add_test(NAME test_bike_loader COMMAND test_bike_loader ${CMAKE_CURRENT_SOURCE_DIR}/test/fixtures/bike_rental.json)

add_executable(test_routing_cache test/test_routing_cache.cpp src/graph.cpp src/Loader.cpp src/taxi.cpp)
target_link_libraries(test_routing_cache PRIVATE nlohmann_json::nlohmann_json nightway_warnings)
add_test(NAME test_routing_cache COMMAND test_routing_cache)

add_executable(test_graph
    test/test_graph.cpp
    src/graph.cpp
)
target_include_directories(test_graph PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(test_graph PRIVATE nightway_warnings)
add_test(NAME test_graph COMMAND test_graph)

add_executable(test_dijkstra
    test/test_dijkstra.cpp
    src/graph.cpp
    src/dijkstra.cpp
)
target_include_directories(test_dijkstra PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(test_dijkstra PRIVATE nightway_warnings)
add_test(NAME test_dijkstra COMMAND test_dijkstra)

add_executable(test_astar
    test/test_astar.cpp
    src/graph.cpp
    src/dijkstra.cpp
    src/astar.cpp
)
target_include_directories(test_astar PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(test_astar PRIVATE nightway_warnings)
add_test(NAME test_astar COMMAND test_astar)

add_executable(test_bus_loader
    test/test_bus_loader.cpp
    src/graph.cpp
    src/dijkstra.cpp
    src/astar.cpp
    src/Loader.cpp
    src/taxi.cpp
)
target_include_directories(test_bus_loader PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_link_libraries(test_bus_loader PRIVATE nlohmann_json::nlohmann_json nightway_warnings)
add_test(NAME test_bus_loader COMMAND test_bus_loader
    ${CMAKE_CURRENT_SOURCE_DIR}/test/fixtures/bus_boarding.json)
