#include "math_pvp_leaderboard_sorter.h"
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>          // 自动转换 std::vector / std::pair
#include <vector>
#include <utility>

namespace py = pybind11;

// ====================== Python 绑定 ======================
PYBIND11_MODULE(math_pvp_leaderboard_sorter, m) {
    m.doc() = "MathPVP leaderboard sorter based on Tarjan & topological sort";

    py::class_<MathPvpRanking>(m, "MathPvpRanking")
        .def(py::init<>(), "default init function")
        .def("mathPvpRanking",
             &MathPvpRanking::mathPvpRanking,
             py::arg("n"),
             py::arg("m"),
             py::arg("match_results"),
             R"pbdoc(
                 Calc MathPvP leaderboard ranking

                 Params:
                     n (int): number of players (numbered 0~n-1)
                     m (int): number of match records
                     match_results (list[tuple[int, int]]): list of match results, each element (a, b) means a -> b (a beats b)

                 return:
                     list[list[int]]: grouped ranking from top to bottom
                                      every sub list contains players that could beat each other
                 )pbdoc"
        );
}