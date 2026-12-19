#pragma once
#include "graph.h"
#include "geo.h"
#include <algorithm>
#include <chrono>
#include <functional>
#include <queue>
#include <stdexcept>
#include <utility>

namespace nightway {
// Directed ALT on a relaxed graph: all edges retain their nonnegative time,
// while fare, walking and bike-ownership restrictions are ignored. Therefore
// its distances are lower bounds, not feasible journey recommendations.
class LandmarkIndex {
public:
    using Distance = long long;
    static constexpr Distance INF = std::numeric_limits<Distance>::max()/4;

    explicit LandmarkIndex(const TransportGraph& graph, std::size_t count = 4,
                           const std::vector<std::string>& explicitIds = {}) {
        const auto started = std::chrono::steady_clock::now();
        token = graph.structureToken();
        auto nodes = graph.getAllNodes();
        std::sort(nodes.begin(), nodes.end(), [](const Node& a, const Node& b) { return a.id<b.id; });
        for (std::size_t i=0; i<nodes.size(); ++i) positions.emplace(nodes[i].id,i);
        Adjacency forward(nodes.size()), reverse(nodes.size());
        for (const auto& node : nodes)
            for (const auto& edge : graph.getEdges(node.id)) {
                const auto from=positions.at(node.id), to=positions.at(edge.to);
                forward[from].emplace_back(to,edge.time);
                reverse[to].emplace_back(from,edge.time);
            }
        if (!explicitIds.empty()) {
            for (const auto& id : explicitIds) {
                if (!positions.count(id) || std::find(ids.begin(),ids.end(),id)!=ids.end())
                    throw std::invalid_argument("Landmarks must be distinct existing node IDs");
                ids.push_back(id);
            }
        } else {
            // Deterministic geographic maximin: spread landmarks out, starting
            // at the lexicographically first ID. This is a policy, not an
            // optimal-landmark claim. Works even on disconnected/zero-time data.
            std::vector<bool> selected(nodes.size(),false);
            std::vector<double> nearest(nodes.size(),std::numeric_limits<double>::infinity());
            std::size_t next=0;
            for (std::size_t k=0; k<std::min(count,nodes.size()); ++k) {
                selected[next]=true;
                ids.push_back(nodes[next].id);
                for (std::size_t i=0; i<nodes.size(); ++i)
                    nearest[i]=std::min(nearest[i],geoDistance(nodes[i].lat,nodes[i].lng,nodes[next].lat,nodes[next].lng));
                double farthest=-1;
                for (std::size_t i=0; i<nodes.size(); ++i)
                    if (!selected[i] && nearest[i]>farthest) { next=i; farthest=nearest[i]; }
            }
        }
        for (const auto& id : ids) {
            fromLandmark.push_back(distances(forward,positions.at(id)));
            toLandmark.push_back(distances(reverse,positions.at(id)));
        }
        preprocessingUs=std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now()-started).count();
    }

    bool matches(const TransportGraph& graph) const { return token && token==graph.structureToken(); }
    const std::vector<std::string>& landmarkIds() const { return ids; }
    long long preparationUs() const { return preprocessingUs; }
    std::size_t distanceTableBytes() const { return ids.size()*positions.size()*2*sizeof(Distance); }

    Distance lowerBound(const std::string& node, const std::string& target) const {
        const auto v=positions.find(node), t=positions.find(target);
        if (v==positions.end() || t==positions.end()) return 0;
        Distance bound=0;
        for (std::size_t k=0; k<ids.size(); ++k) {
            // d(L,t)-d(L,v) and d(v,L)-d(t,L); never subtract infinity.
            const auto lv=fromLandmark[k][v->second], lt=fromLandmark[k][t->second];
            const auto vl=toLandmark[k][v->second], tl=toLandmark[k][t->second];
            if (lv!=INF && lt!=INF) bound=std::max(bound,lt-lv);
            if (vl!=INF && tl!=INF) bound=std::max(bound,vl-tl);
        }
        return bound;
    }

private:
    using Adjacency = std::vector<std::vector<std::pair<std::size_t,int>>>;
    static std::vector<Distance> distances(const Adjacency& adjacency,std::size_t start) {
        std::vector<Distance> result(adjacency.size(),INF);
        using Entry=std::pair<Distance,std::size_t>;
        std::priority_queue<Entry,std::vector<Entry>,std::greater<Entry>> queue;
        result[start]=0; queue.emplace(0,start);
        while (!queue.empty()) {
            const auto [current,node]=queue.top(); queue.pop();
            if (current!=result[node]) continue;
            for (const auto& [to,time] : adjacency[node]) {
                if (current>INF-time) continue;
                const auto next=current+time;
                if (next<result[to]) { result[to]=next; queue.emplace(next,to); }
            }
        }
        return result;
    }
    TransportGraph::StructureToken token;
    std::unordered_map<std::string,std::size_t> positions;
    std::vector<std::string> ids;
    std::vector<std::vector<Distance>> fromLandmark,toLandmark;
    long long preprocessingUs=0;
};
}
