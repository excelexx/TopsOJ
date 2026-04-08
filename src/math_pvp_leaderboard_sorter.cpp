#include <iostream>
#include <vector>
#include <algorithm>
#include <queue>
#define maxn 100005

using namespace std;

//-------- these are for denoting the graphs

int n;//total n nodes, numbered 0 ~ n-1
int m;//total m sides
vector<int> sides[maxn];//j in sides[i] : exists a side i->j

int total_scc = 0;//total number of scc
vector<int> scc[maxn];//j in scc[i] : node j belongs to scc i
int belong_scc[maxn];//belong_scc[i] = j : node i belongs to scc j
vector<int> scc_sides[maxn];//j in scc_sides[i] : exists a side i->j, where i and j are sccs


//--------- these are graph calculations
int stack_nodes[maxn];//used to order sccs
int top_stack_nodes = 0;

int reached_time[maxn];//-1 means not reached yet
int reached_cnt = 0;

bool in_stack[maxn];

int tarjan(int current){//returns lowest achieveable time stamp
	if(reached_time[current] != -1){
		//this will be the potential lowest timestamp
		if(in_stack[current]) return reached_time[current];
		else return maxn;
	}
	
	stack_nodes[top_stack_nodes] = current;
	in_stack[current] = 1;
	top_stack_nodes ++;
	
	reached_time[current] = reached_cnt;
	int lowest = reached_cnt;
	reached_cnt ++;
	
	for(int i=0;i<sides[current].size();i++){
		lowest = min(lowest, tarjan(sides[current][i]));
	}
		
	if(lowest == reached_time[current]){
		//if this is the root of a scc
		//pop everything including and after this node
		//everything popped belongs to the same scc
		int pop_node;
		while(stack_nodes[top_stack_nodes] != current){
			//while checks if the previously popped node is the root
			//hence when the loop ends, current is already popped
			pop_node = stack_nodes[top_stack_nodes - 1];
			
			scc[total_scc].push_back(pop_node);
			belong_scc[pop_node] = total_scc;
			in_stack[pop_node] = 0;
			
			top_stack_nodes --;
		}
		
		total_scc ++;
	}
	return lowest;
	
}

void initiation(){
	//assume n already had a value
	top_stack_nodes = 0;
	reached_cnt = 0;
	
	for(int i=0;i<n+5;i++){
		reached_time[i] = -1;
		stack_nodes[i] = -1;//to ensure garbage value won't coincide with current
		in_stack[i] = 0;
		belong_scc[i] = -1;
		
		scc[i].clear();
		scc_sides[i].clear();
		sides[i].clear();  // 保险起见
	}
}



//--------- these are temporary variables for inputting
int a,b;


// --------- topological sort on condensed graph (DAG)
vector<int> topo_order;
int indegree[maxn];

void compute_topological_order() {
    topo_order.clear();
    for(int i = 0; i < total_scc; i++) {
        indegree[i] = 0;
    }
    for(int i = 0; i < total_scc; i++) {
        for(int j : scc_sides[i]) {
            indegree[j]++;
        }
    }
    std::queue<int> q;
    for(int i = 0; i < total_scc; i++) {
        if(indegree[i] == 0) {
            q.push(i);
        }
    }
    while(!q.empty()) {
        int u = q.front(); q.pop();
        topo_order.push_back(u);
        for(int v : scc_sides[u]) {
            indegree[v]--;
            if(indegree[v] == 0) {
                q.push(v);
            }
        }
    }
    // output topological sort
    cout << "node id after topological sort" <<endl;
    for(int i = 0; i < (int)topo_order.size(); ++i) {
        for(int j=0; j<scc[topo_order[i]].size(); j++){
			cout<<scc[topo_order[i]][j]<<' ';
		}
		cout<<endl;
    }
    cout << endl;
    if((int)topo_order.size() != total_scc) {
        cout << "warning: loops detected in scc graph (theoretically impossible" << endl;
    }
}


int main()
{
	//--------- input & init
	cin>>n>>m;
	
	initiation();
	
	for(int i=0;i<m;i++){
		cin>>a>>b;//side a->b, input ensures unique (a,b)
		sides[a].push_back(b);
	}
	
	//--------- run tarjan
	
	for(int i=0;i<n;i++) if(reached_time[i] == -1) tarjan(i);
	
	//--------- construct condensed map (should have no loops)
	
	for(int i=0;i<n;i++){
		for(int j=0; j<sides[i].size(); j++){
			if(belong_scc[i] != belong_scc[sides[i][j]]){
				scc_sides[belong_scc[i]].push_back(belong_scc[sides[i][j]]);
			}
		}
	}
	// remove duplicate scc_sides
	for(int i = 0; i < total_scc; i++) {
		if(!scc_sides[i].empty()) {
			std::sort(scc_sides[i].begin(), scc_sides[i].end());
			auto last = std::unique(scc_sides[i].begin(), scc_sides[i].end());
			scc_sides[i].erase(last, scc_sides[i].end());
		}
	}
	
	// run topological sort
	compute_topological_order();
	
	return 0;
}
