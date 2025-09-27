#include <string>
#include <iostream>
#include <filesystem>
#include <fstream>
#include <vector>
#include <map>
#include <utility>  // For std::pair
#include <queue>
#include <stack>
#include <chrono>
#include <climits>  // Required for INT_MAX
#include <algorithm>

typedef std::pair<std::string, std::string> Node;
typedef std::pair<Node, int> Edge;
typedef std::map<Node, std::vector<Edge>> Graph;

std::vector<Node> bfs(const Graph& graph, const Node& start, const Node& goal, int& lookups, int& searchfront) {
    // Queue for BFS; stores nodes to explore and the path to reach them
    std::queue<std::pair<Node, std::vector<Node>>> q;

    // Map to track visited nodes
    std::map<Node, bool> visited;

    // Start BFS with the start node
    q.push({ start, {start} });
    visited[start] = true;

    while (!q.empty()) {
        if (q.size() > searchfront) {
            searchfront = q.size();
        }
        Node current = q.front().first;
        std::vector<Node> path = q.front().second;
        q.pop();

        // If we reach the goal, return the path
        if (current == goal) {
            return path;
        }

        // Explore neighbors (edges connected to current node)
        if (graph.find(current) != graph.end()) {
            for (const Edge& edge : graph.at(current)) {
                lookups++;
                Node neighbor = edge.first;
                if (visited.find(neighbor) == visited.end()) {
                    visited[neighbor] = true;
                    std::vector<Node> newPath = path;
                    newPath.push_back(neighbor);
                    q.push({ neighbor, newPath });
                }
            }
        }
    }

    // Return an empty path if goal is not reachable
    return {};
}

std::vector<Node> dfs(const Graph& graph, const Node& start, const Node& goal, int& lookups, int& searchfront) {
    // Stack for DFS; stores nodes to explore and the path to reach them
    std::stack<std::pair<Node, std::vector<Node>>> stack;

    // Map to track visited nodes
    std::map<Node, bool> visited;

    // Start DFS with the start node
    stack.push({ start, {start} });
    visited[start] = true;

    while (!stack.empty()) {
        if (stack.size() > searchfront) {
            searchfront = stack.size();
        }
        Node current = stack.top().first;
        std::vector<Node> path = stack.top().second;
        stack.pop();

        // If we reach the goal, return the path
        if (current == goal) {
            return path;
        }

        // Explore neighbors (edges connected to current node)
        if (graph.find(current) != graph.end()) {
            for (const Edge& edge : graph.at(current)) {
                lookups++;
                Node neighbor = edge.first;
                if (visited.find(neighbor) == visited.end()) {
                    visited[neighbor] = true;
                    std::vector<Node> newPath = path;
                    newPath.push_back(neighbor);
                    stack.push({ neighbor, newPath });
                }
            }
        }
    }

    // Return an empty path if goal is not reachable
    return {};
}

struct Compare {
    bool operator()(const std::pair<Node, int>& a, const std::pair<Node, int>& b) {
        return a.second > b.second; // Compare by distance (min-heap)
    }
};

// Dijkstra's algorithm to find the shortest path from start to goal
std::vector<Node> dijkstra(const Graph& graph, const Node& start, const Node& goal, int& lookups, int& searchfront) {

    bool upfrontInit = false;


    // Priority queue to store (node, distance) pairs with the smallest distance at the top
    std::priority_queue<std::pair<Node, int>, std::vector<std::pair<Node, int>>, Compare> pq;

    // Map to store the shortest distance to each node
    std::map<Node, int> dist;

    // Map to store the previous node in the shortest path
    std::map<Node, Node> prev;

    // Initialize distances to infinity, except for the start node
    if (upfrontInit) {
        for (const auto& pair : graph) {
            lookups++;
            dist[pair.first] = INT_MAX;
            for (const Edge& edge : pair.second) {
                dist[edge.first] = INT_MAX; // Include the destination node
            }
        }
    }
    
    dist[start] = 0;

    // Push the start node with distance 0 into the priority queue
    pq.push({ start, 0 });

    // Process the graph
    while (!pq.empty()) {
        if (pq.size() > searchfront) {
            searchfront = pq.size();
        }
        // Get the node with the smallest distance
        Node current = pq.top().first;
        int current_dist = pq.top().second;
        pq.pop();

        // If we reached the goal, reconstruct the path and return it
        if (current == goal) {
            std::vector<Node> path;
            while (current != start) {
                path.push_back(current);
                current = prev[current];
            }
            path.push_back(start);
            std::reverse(path.begin(), path.end());
            return path;
        }

        // Explore the neighbors of the current node
        if (graph.find(current) != graph.end()) {  // Check if current exists in the graph (meaning it has a follower)
            for (const Edge& edge : graph.at(current)) {
                lookups++;
                Node neighbor = edge.first;
                int weight = edge.second;

                // Calculate the new tentative distance
                int new_dist = current_dist + weight;

                if (!upfrontInit && dist.find(neighbor) == dist.end()) {
                    dist[neighbor] = INT_MAX;
                }

                // If the new distance is shorter, update it
                if (new_dist < dist[neighbor]) {
                    dist[neighbor] = new_dist;
                    prev[neighbor] = current;
                    pq.push({ neighbor, new_dist });
                }
            }
        }
    }

    // Return an empty path if no path exists
    return {};
}

// Heuristic function (Manhattan distance)
int heuristic(const Node& a, const Node& b, const int& bias) {
    // Extract X and Y coordinates for node 'a'
    size_t posY1 = a.first.find("Y");
    int x1 = stoi(a.first.substr(1, posY1 - 1)); // Extract substring after 'X' and before 'Y'
    int y1 = stoi(a.first.substr(posY1 + 1));    // Extract substring after 'Y'

    // Extract X and Y coordinates for node 'b'
    size_t posY2 = b.first.find("Y");
    int x2 = stoi(b.first.substr(1, posY2 - 1)); // Extract substring after 'X' and before 'Y'
    int y2 = stoi(b.first.substr(posY2 + 1));    // Extract substring after 'Y'

    // Compute Manhattan distance and apply bias
    return (abs(x1 - x2) + abs(y1 - y2)) * bias;
}

// A* search algorithm to find the shortest path from start to goal
std::vector<Node> astar(const Graph& graph, const Node& start, const Node& goal, int& lookups, int& searchfront,const bool& quality) {


    auto startTimeStar = std::chrono::high_resolution_clock::now();
    if (quality) {
        std::cout << std::endl << "Full Astar time analysis:" << std::endl;
    }


    //decides how important the heuristic is compared to the path legths, bigger number means the algorithm will be faster but less accurate
    int heuristicBias = 100;
    bool upfrontInit = false;

    // Priority queue to store (node, f(n)) pairs with the smallest f(n) at the top
    std::priority_queue<std::pair<Node, int>, std::vector<std::pair<Node, int>>, Compare> pq;

    // Maps to store g(n), f(n), and previous node
    std::map<Node, int> g;  // g(n): cost to reach node n from start
    std::map<Node, int> f;  // f(n): estimated cost (g(n) + h(n))
    std::map<Node, Node> prev;  // Store the previous node for path reconstruction

    // Initialize all g(n) values to infinity, except for the start node
    if (upfrontInit) {
        for (const auto& pair : graph) {
            lookups++;
            g[pair.first] = INT_MAX;
            f[pair.first] = INT_MAX;
            for (const Edge& edge : pair.second) {
                g[edge.first] = INT_MAX;
                f[edge.first] = INT_MAX;
            }
        }
    }
    

    g[start] = 0;
    f[start] = heuristic(start, goal, heuristicBias);  // f(start) = g(start) + h(start)

    pq.push({ start, f[start] });

    if (quality) {
        auto duration = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::high_resolution_clock::now() - startTimeStar);
        std::cout << "Init Astar time: " << duration.count() << "ms" << std::endl;
    }

    while (!pq.empty()) {
        if (pq.size() > searchfront) {
            searchfront = pq.size();
        }
        Node current = pq.top().first;
        pq.pop();

        // If we reached the goal, reconstruct the path and return it
        if (current == goal) {
            std::vector<Node> path;
            while (current != start) {
                path.push_back(current);
                current = prev[current];
            }
            path.push_back(start);
            std::reverse(path.begin(), path.end());
            if (!quality) {
                return path;
            }
            else {
                auto duration = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::high_resolution_clock::now() - startTimeStar);
                std::cout << "Pathlength " << path.size() << " at " << duration.count() << "ms (incl. init)" << std::endl;
            }
        }

        // Explore the neighbors of the current node
        if (graph.find(current) != graph.end()) {  // Check if current exists in the graph (meaning it has a follower)
            for (const Edge& edge : graph.at(current)) {
                lookups++;
                Node neighbor = edge.first;
                int weight = edge.second;

                // Only initialize g and f for unvisited neighbors
                if (!upfrontInit && g.find(neighbor) == g.end()) {
                    g[neighbor] = INT_MAX;
                    f[neighbor] = INT_MAX;
                }

                // Calculate g(neighbor) and f(neighbor)
                int tentative_g = g[current] + weight;
                int tentative_f = tentative_g + heuristic(neighbor, goal, heuristicBias);

                // If we found a better path to the neighbor, update it
                if (tentative_f < f[neighbor]) {
                    g[neighbor] = tentative_g;
                    f[neighbor] = tentative_f;
                    prev[neighbor] = current;
                    pq.push({ neighbor, f[neighbor] });
                }
            }
        }
    }

    // If quality is true, reconstruct the optimal path after processing all nodes
    if (quality && g.find(goal) != g.end() && g[goal] < INT_MAX) {
        std::vector<Node> path;
        Node current = goal;
        while (current != start) {
            path.push_back(current);
            current = prev[current];
        }
        path.push_back(start);
        std::reverse(path.begin(), path.end());
        auto duration = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::high_resolution_clock::now() - startTimeStar);
        std::cout << "Searched everything at " << duration.count() << "ms (incl. init)" << std::endl;
        return path;
    }

    // Return an empty path if no path exists
    return {};
}


int main(int argc, char* argv[])
{
    

    if (argc == 1) {
        std::cout << "Usage (Windows):" << std::endl;
        std::cout << ".\\Pathfinder.exe PROJECT_DIRECTORY PATH" << std::endl;
        //std::cout << ".\\Pathfinder.exe PROJECT_DIRECTORY PATH  [QUALITY ALGORYTHM]" << std::endl;
        std::cout << "Usage (Linux):" << std::endl;
        std::cout << "./PathfinderLinux PROJECT_DIRECTORY PATH" << std::endl;
        //std::cout << "./PathfinderLinux PROJECT_DIRECTORY PATH [QUALITY ALGORYTHM]" << std::endl;
        std::cout << "Path: e.g. X1Y1,LA_O,X1Y1,LH_I0" << std::endl;
        //std::cout << "Quality: 1 for fastest result, 2 for best result (only for Astar)" << std::endl;
        //std::cout << "Algorythms: BFS DFS Dijkstra Astar" << std::endl << std::endl;
        return 0;
    }

    std::cout << "Processing arguments..." << std::endl;

    std::filesystem::path projectPath = std::filesystem::current_path() / argv[1];
    if (!std::filesystem::exists(projectPath)) {
        std::cout << "Project " << projectPath.string() << " does not exist!" << std::endl;
        return 0;
    }

    std::pair<Node, Node> task;
    std::stringstream taskstream(argv[2]);
    std::string token;
    std::getline(taskstream, token, ',');
    task.first.first = token;
    std::getline(taskstream, token, ',');
    task.first.second = token;
    std::getline(taskstream, token, ',');
    task.second.first = token;
    std::getline(taskstream, token, ',');
    task.second.second = token;

    int quality = 2;
    std::string algostring = "Astar";

    //Take optional arguments for algorythm and quality
    if(argc == 5){
        quality = std::stoi(argv[3]);
        algostring = std::string(argv[4]);
    }

    auto startTime0 = std::chrono::high_resolution_clock::now();

    std::string line;
    std::stringstream ss;
    std::map<std::pair<int, int>, std::vector<std::string>> internalPorts;
    

    Graph wires;
    Node start;
    Edge end;

    std::cout << "Reading pips file..." << std::endl;

    std::ifstream pipfile(projectPath / ".FABulous" / "pips.txt");
    if (!pipfile) {
        std::cerr << "Could not open the pips file!" << std::endl;
        return 1;
    }
    
    while (std::getline(pipfile, line)) {
        if (line[0] != '#') {
            ss.clear();
            ss << line;
            std::getline(ss, token, ',');
            start.first = token;
            std::getline(ss, token, ',');
            start.second = token;
            std::getline(ss, token, ',');
            end.first.first = token;
            std::getline(ss, token, ',');
            end.first.second = token;
            std::getline(ss, token, ',');
            end.second = std::stoi(token);
            std::getline(ss, token, ','); //skip name

            wires[start].push_back(end);
        }
    }

    pipfile.close();

    auto stopTime0 = std::chrono::high_resolution_clock::now();

    std::cout << "Calculating Path..." << std::endl;
    int lookups = 0;
    int searchfront = 0;

    auto startTime1 = std::chrono::high_resolution_clock::now();
    std::vector<Node> solution;
    if (algostring == "BFS") {
        solution = bfs(wires, task.first, task.second, lookups, searchfront);
    }
    else if (algostring == "DFS") {
        solution = dfs(wires, task.first, task.second, lookups, searchfront);
    }
    else if (algostring == "Dijkstra") {
        solution = dijkstra(wires, task.first, task.second, lookups, searchfront);
    }
    else if (algostring == "Astar") {
        solution = astar(wires, task.first, task.second, lookups, searchfront, (quality==2));
    }
    else {
        std::cout << "Unknown algorythm selected" << std::endl;
        return 0;
    }
    auto stopTime1 = std::chrono::high_resolution_clock::now();

    std::cout << std::endl << "Full Path:" << std::endl;


    for (auto &waypoint : solution) {
        std::cout << waypoint.first << "," << waypoint.second << std::endl;
    }

    std::cout << std::endl << "Pathlength: " << solution.size() << std::endl;
    std::cout << "Lookups: " << lookups << std::endl;
    std::cout << "Max searchfront: " << searchfront << std::endl;

    auto duration0 = std::chrono::duration_cast<std::chrono::milliseconds>(stopTime0 - startTime0);
    auto duration1 = std::chrono::duration_cast<std::chrono::milliseconds>(stopTime1 - startTime1);

    std::cout << "Read file time: " << duration0.count() << "ms, Search path time: " << duration1.count() << "ms" << std::endl;

    return 0;
}
