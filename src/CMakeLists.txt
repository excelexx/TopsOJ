cmake_minimum_required(VERSION 3.12)
project(math_pvp_leaderboard_sorter LANGUAGES CXX)

find_package(Python3 REQUIRED COMPONENTS Interpreter Development)
find_package(pybind11 REQUIRED HINTS "${Python3_SITELIB}" CONFIG)

pybind11_add_module(math_pvp_leaderboard_sorter
    cpp/bindings.cpp
    cpp/math_pvp_leaderboard_sorter.cpp
)

target_compile_features(math_pvp_leaderboard_sorter PRIVATE cxx_std_17)

# 让编译器能找到头文件（强烈推荐加上）
target_include_directories(math_pvp_leaderboard_sorter PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/cpp
)

set_target_properties(math_pvp_leaderboard_sorter PROPERTIES
    VISIBILITY_INLINES_HIDDEN ON
    POSITION_INDEPENDENT_CODE ON
)