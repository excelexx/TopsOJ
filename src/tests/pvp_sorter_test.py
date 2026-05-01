import math_pvp_leaderboard_sorter

solver = math_pvp_leaderboard_sorter.MathPvpRanking()

#this is a test case
n1, m1 = 3 , 3
edges1 = [(0,1),(1,2),(2,0)]
print(solver.mathPvpRanking(n1, m1, edges1))
