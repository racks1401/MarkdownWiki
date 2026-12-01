---
title: Graph Traversals & Topological Sort
tags:
  - algorithms
  - graphs
  - interview
created: 2026-11-16
updated: 2026-11-28
---

# Graph Traversals & Topological Sort

Graph algorithms model dependency chains, knowledge backlinks, and shortest-path routing.

## BFS vs. DFS

| Algorithm | Data Structure | Complexity | Primary Use Case |
| --- | --- | --- | --- |
| Breadth-First Search (BFS) | Queue (`deque`) | `O(V + E)` | Unweighted shortest path, level order |
| Depth-First Search (DFS) | Recursion / Stack | `O(V + E)` | Cycle detection, connected components |

## Kahn's Topological Sort

Directed acyclic graphs (DAGs) support linear dependency ordering using in-degree counting:

```python
from collections import deque


def topo_sort(nodes: list[str], edges: list[tuple[str, str]]) -> list[str]:
    adj = {n: [] for n in nodes}
    indegree = {n: 0 for n in nodes}
    for src, dst in edges:
        adj[src].append(dst)
        indegree[dst] += 1

    queue = deque([n for n, deg in indegree.items() if deg == 0])
    order = []
    while queue:
        curr = queue.popleft()
        order.append(curr)
        for nxt in adj[curr]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return order
```

## Knowledge Graph Applications

Wiki backlink graphs and [[git-internals|Git's commit DAG]] both rely on directed graph traversal.

:::flashcard
Q: What is the time complexity of BFS and DFS on an adjacency list graph?
A: `O(V + E)`, where `V` is the number of vertices and `E` is the number of edges.
:::
