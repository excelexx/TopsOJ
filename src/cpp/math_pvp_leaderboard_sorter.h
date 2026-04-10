#ifndef MATH_PVP_LEADERBOARD_SORTER_H
#define MATH_PVP_LEADERBOARD_SORTER_H

#include <vector>
#include <utility>

#define maxn 100005

class MathPvpRanking {
private:
    std::vector<int> *sides;
    std::vector<int> *scc;
    std::vector<int> *scc_sides;
    int *belong_scc;
    int *reached_time;
    int *stack_nodes;
    bool *in_stack;
    int *indegree;

    int n;
    int m;
    int total_scc;
    int top_stack_nodes;
    int reached_cnt;
    std::vector<int> topo_order;
    int a, b;

    // 私有辅助函数声明
    int tarjan(int current);
    void initiation();
    std::vector<std::vector<int>> compute_topological_order();

public:
    MathPvpRanking();
    ~MathPvpRanking();
    
    std::vector<std::vector<int>> mathPvpRanking(int n, int m, std::vector<std::pair<int, int>> match_results);
};

#endif // MATH_PVP_LEADERBOARD_SORTER_H
