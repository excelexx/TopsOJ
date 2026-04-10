#include "math_pvp_leaderboard_sorter.h"
#include <iostream>
#include <vector>
#include <utility>

using namespace std;

int main() {
    MathPvpRanking solver;

    // ==================== 测试样例 1 ====================
    // 线性链：0->1->2->3（无环，4个独立SCC）
    int n1 = 4;
    int m1 = 3;
    std::vector<std::pair<int, int>> edges1 = {{0, 1}, {1, 2}, {2, 3}};
    auto result1 = solver.mathPvpRanking(n1, m1, edges1);
    std::cout << "=== 测试样例 1 (线性链 0->1->2->3) ===" << std::endl;
    for (const auto& group : result1) {
        for (int node : group) {
            std::cout << node << " ";
        }
        std::cout << std::endl;
    }
    std::cout << std::endl;

    // ==================== 测试样例 2 ====================
    // 单个强连通分量（环 0->1->2->0）
    int n2 = 3;
    int m2 = 3;
    std::vector<std::pair<int, int>> edges2 = {{0, 1}, {1, 2}, {2, 0}};
    auto result2 = solver.mathPvpRanking(n2, m2, edges2);
    std::cout << "=== 测试样例 2 (单个环 0->1->2->0) ===" << std::endl;
    for (const auto& group : result2) {
        for (int node : group) {
            std::cout << node << " ";
        }
        std::cout << std::endl;
    }
    std::cout << std::endl;

    // ==================== 测试样例 3 ====================
    // 两个SCC，SCC1 -> SCC2（0<->1  和  2<->3，额外 1->2）
    int n3 = 5;
    int m3 = 5;
    std::vector<std::pair<int, int>> edges3 = {{0, 1}, {1, 0}, {2, 3}, {3, 2}, {1, 2}};
    auto result3 = solver.mathPvpRanking(n3, m3, edges3);
    std::cout << "=== 测试样例 3 (两个SCC + 边连接：0<->1 -> 2<->3) ===" << std::endl;
    for (const auto& group : result3) {
        for (int node : group) {
            std::cout << node << " ";
        }
        std::cout << std::endl;
    }
    std::cout << std::endl;

    // ==================== 测试样例 4 ====================
    // 无边，完全独立的3个节点
    int n4 = 3;
    int m4 = 0;
    std::vector<std::pair<int, int>> edges4 = {};
    auto result4 = solver.mathPvpRanking(n4, m4, edges4);
    std::cout << "=== 测试样例 4 (无边，3个独立节点) ===" << std::endl;
    for (const auto& group : result4) {
        for (int node : group) {
            std::cout << node << " ";
        }
        std::cout << std::endl;
    }
    std::cout << std::endl;

    // ==================== 测试样例 5 ====================
    // 单个节点（边界情况）
    int n5 = 1;
    int m5 = 0;
    std::vector<std::pair<int, int>> edges5 = {};
    auto result5 = solver.mathPvpRanking(n5, m5, edges5);
    std::cout << "=== 测试样例 5 (单个节点) ===" << std::endl;
    for (const auto& group : result5) {
        for (int node : group) {
            std::cout << node << " ";
        }
        std::cout << std::endl;
    }
    std::cout << std::endl;

    return 0;
}
