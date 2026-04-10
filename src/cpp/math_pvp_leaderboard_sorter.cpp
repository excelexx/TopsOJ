
#include "math_pvp_leaderboard_sorter.h"
#include <iostream>
#include <algorithm>
#include <queue>

using namespace std;

MathPvpRanking::MathPvpRanking() {
    sides = new vector<int>[maxn];
    scc = new vector<int>[maxn];
    scc_sides = new vector<int>[maxn];
    belong_scc = new int[maxn];
    reached_time = new int[maxn];
    stack_nodes = new int[maxn];
    in_stack = new bool[maxn];
    indegree = new int[maxn];
}

MathPvpRanking::~MathPvpRanking() {
    delete[] sides;
    delete[] scc;
    delete[] scc_sides;
    delete[] belong_scc;
    delete[] reached_time;
    delete[] stack_nodes;
    delete[] in_stack;
    delete[] indegree;
}

int MathPvpRanking::tarjan(int current) {
    if (reached_time[current] != -1) {
        if (in_stack[current]) return reached_time[current];
        else return maxn;
    }
    stack_nodes[top_stack_nodes] = current;
    in_stack[current] = 1;
    top_stack_nodes++;
    reached_time[current] = reached_cnt;
    int lowest = reached_cnt;
    reached_cnt++;
    for (int i = 0; i < sides[current].size(); i++) {
        lowest = min(lowest, tarjan(sides[current][i]));
    }
    if (lowest == reached_time[current]) {
        int pop_node;
        while (stack_nodes[top_stack_nodes] != current) {
            pop_node = stack_nodes[top_stack_nodes - 1];
            scc[total_scc].push_back(pop_node);
            belong_scc[pop_node] = total_scc;
            in_stack[pop_node] = 0;
            top_stack_nodes--;
        }
        total_scc++;
    }
    return lowest;
}

void MathPvpRanking::initiation() {
    top_stack_nodes = 0;
    reached_cnt = 0;
    for (int i = 0; i < n + 5; i++) {
        reached_time[i] = -1;
        stack_nodes[i] = -1;
        in_stack[i] = 0;
        belong_scc[i] = -1;
        scc[i].clear();
        scc_sides[i].clear();
        sides[i].clear();
    }
}

vector<vector<int>> MathPvpRanking::compute_topological_order() {
    topo_order.clear();
    for (int i = 0; i < total_scc; i++) {
        indegree[i] = 0;
    }
    for (int i = 0; i < total_scc; i++) {
        for (int j : scc_sides[i]) {
            indegree[j]++;
        }
    }
    std::queue<int> q;
    for (int i = 0; i < total_scc; i++) {
        if (indegree[i] == 0) {
            q.push(i);
        }
    }
    while (!q.empty()) {
        int u = q.front(); q.pop();
        topo_order.push_back(u);
        for (int v : scc_sides[u]) {
            indegree[v]--;
            if (indegree[v] == 0) {
                q.push(v);
            }
        }
    }
    vector<vector<int>> result;
    for (int i = 0; i < (int)topo_order.size(); ++i) {
        vector<int> curr_scc;
        for (int j = 0; j < scc[topo_order[i]].size(); j++) {
            curr_scc.push_back(scc[topo_order[i]][j]);
        }
        result.push_back(curr_scc);
    }
    return result;
}

vector<vector<int>> MathPvpRanking::mathPvpRanking(int n, int m, vector<pair<int, int>> match_results) {
    this->n = n;
    this->m = m;
    total_scc = 0;
    initiation();
    for (int i = 0; i < m; i++) {
        a = match_results[i].first;
        b = match_results[i].second;
        sides[a].push_back(b);
    }
    for (int i = 0; i < n; i++) if (reached_time[i] == -1) tarjan(i);
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < sides[i].size(); j++) {
            if (belong_scc[i] != belong_scc[sides[i][j]]) {
                scc_sides[belong_scc[i]].push_back(belong_scc[sides[i][j]]);
            }
        }
    }
    for (int i = 0; i < total_scc; i++) {
        if (!scc_sides[i].empty()) {
            std::sort(scc_sides[i].begin(), scc_sides[i].end());
            auto last = std::unique(scc_sides[i].begin(), scc_sides[i].end());
            scc_sides[i].erase(last, scc_sides[i].end());
        }
    }
    return compute_topological_order();
}
