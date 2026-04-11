cmake_minimum_required(VERSION 3.12)
project(math_pvp_leaderboard_sorter LANGUAGES CXX)

include(FetchContent)
FetchContent_Declare(
  pybind11
  GIT_REPOSITORY https://github.com/pybind/pybind11.git
  GIT_TAG        v2.13.6     # 稳定版，已完美支持 Python 3.11+
)
FetchContent_MakeAvailable(pybind11)

find_package(Python3 REQUIRED COMPONENTS Interpreter Development)

pybind11_add_module(math_pvp_leaderboard_sorter
    bindings.cpp
    math_pvp_leaderboard_sorter.cpp
)

target_compile_features(math_pvp_leaderboard_sorter PRIVATE cxx_std_17)

target_include_directories(math_pvp_leaderboard_sorter PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
)

set_target_properties(math_pvp_leaderboard_sorter PROPERTIES
    VISIBILITY_INLINES_HIDDEN ON
    POSITION_INDEPENDENT_CODE ON
)