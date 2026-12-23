"""Coding practice tracker (no Claude): two problems a day by pattern, with spaced review of the ones you missed.

When an interview or online assessment is coming up, the patterns its prep guide names come first.
State lives in jobs/practice.json; you log each problem with `practice done`.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from .data import Config
from .store import locks_jobs, write_atomic

# Pattern -> [(slug, title, difficulty)]. Public LeetCode problems, grouped the way most new-grad prep lists are.
BANK: dict[str, list[tuple[str, str, str]]] = {
    "arrays & hashing": [
        ("contains-duplicate", "Contains Duplicate", "E"), ("valid-anagram", "Valid Anagram", "E"),
        ("two-sum", "Two Sum", "E"), ("group-anagrams", "Group Anagrams", "M"),
        ("top-k-frequent-elements", "Top K Frequent Elements", "M"),
        ("product-of-array-except-self", "Product of Array Except Self", "M"),
        ("valid-sudoku", "Valid Sudoku", "M"), ("longest-consecutive-sequence", "Longest Consecutive Sequence", "M")],
    "two pointers": [
        ("valid-palindrome", "Valid Palindrome", "E"),
        ("two-sum-ii-input-array-is-sorted", "Two Sum II - Input Array Is Sorted", "M"), ("3sum", "3Sum", "M"),
        ("container-with-most-water", "Container With Most Water", "M"), ("trapping-rain-water", "Trapping Rain Water", "H")],
    "sliding window": [
        ("best-time-to-buy-and-sell-stock", "Best Time to Buy and Sell Stock", "E"),
        ("longest-substring-without-repeating-characters", "Longest Substring Without Repeating Characters", "M"),
        ("longest-repeating-character-replacement", "Longest Repeating Character Replacement", "M"),
        ("permutation-in-string", "Permutation in String", "M"),
        ("minimum-window-substring", "Minimum Window Substring", "H"),
        ("sliding-window-maximum", "Sliding Window Maximum", "H")],
    "stack": [
        ("valid-parentheses", "Valid Parentheses", "E"), ("min-stack", "Min Stack", "M"),
        ("evaluate-reverse-polish-notation", "Evaluate Reverse Polish Notation", "M"),
        ("generate-parentheses", "Generate Parentheses", "M"), ("daily-temperatures", "Daily Temperatures", "M"),
        ("car-fleet", "Car Fleet", "M"), ("largest-rectangle-in-histogram", "Largest Rectangle in Histogram", "H")],
    "binary search": [
        ("binary-search", "Binary Search", "E"), ("search-a-2d-matrix", "Search a 2D Matrix", "M"),
        ("koko-eating-bananas", "Koko Eating Bananas", "M"),
        ("find-minimum-in-rotated-sorted-array", "Find Minimum in Rotated Sorted Array", "M"),
        ("search-in-rotated-sorted-array", "Search in Rotated Sorted Array", "M"),
        ("time-based-key-value-store", "Time Based Key-Value Store", "M"),
        ("median-of-two-sorted-arrays", "Median of Two Sorted Arrays", "H")],
    "linked list": [
        ("reverse-linked-list", "Reverse Linked List", "E"), ("merge-two-sorted-lists", "Merge Two Sorted Lists", "E"),
        ("linked-list-cycle", "Linked List Cycle", "E"), ("reorder-list", "Reorder List", "M"),
        ("remove-nth-node-from-end-of-list", "Remove Nth Node From End of List", "M"),
        ("copy-list-with-random-pointer", "Copy List with Random Pointer", "M"), ("add-two-numbers", "Add Two Numbers", "M"),
        ("find-the-duplicate-number", "Find the Duplicate Number", "M"), ("lru-cache", "LRU Cache", "M"),
        ("merge-k-sorted-lists", "Merge k Sorted Lists", "H"), ("reverse-nodes-in-k-group", "Reverse Nodes in k-Group", "H")],
    "trees": [
        ("invert-binary-tree", "Invert Binary Tree", "E"), ("maximum-depth-of-binary-tree", "Maximum Depth of Binary Tree", "E"),
        ("diameter-of-binary-tree", "Diameter of Binary Tree", "E"), ("balanced-binary-tree", "Balanced Binary Tree", "E"),
        ("same-tree", "Same Tree", "E"), ("subtree-of-another-tree", "Subtree of Another Tree", "E"),
        ("lowest-common-ancestor-of-a-binary-search-tree", "Lowest Common Ancestor of a BST", "M"),
        ("binary-tree-level-order-traversal", "Binary Tree Level Order Traversal", "M"),
        ("binary-tree-right-side-view", "Binary Tree Right Side View", "M"),
        ("count-good-nodes-in-binary-tree", "Count Good Nodes in Binary Tree", "M"),
        ("validate-binary-search-tree", "Validate Binary Search Tree", "M"),
        ("kth-smallest-element-in-a-bst", "Kth Smallest Element in a BST", "M"),
        ("construct-binary-tree-from-preorder-and-inorder-traversal", "Construct Binary Tree from Preorder and Inorder", "M"),
        ("binary-tree-maximum-path-sum", "Binary Tree Maximum Path Sum", "H"),
        ("serialize-and-deserialize-binary-tree", "Serialize and Deserialize Binary Tree", "H")],
    "tries": [
        ("implement-trie-prefix-tree", "Implement Trie (Prefix Tree)", "M"),
        ("design-add-and-search-words-data-structure", "Design Add and Search Words Data Structure", "M"),
        ("word-search-ii", "Word Search II", "H")],
    "heap / priority queue": [
        ("kth-largest-element-in-a-stream", "Kth Largest Element in a Stream", "E"), ("last-stone-weight", "Last Stone Weight", "E"),
        ("k-closest-points-to-origin", "K Closest Points to Origin", "M"),
        ("kth-largest-element-in-an-array", "Kth Largest Element in an Array", "M"), ("task-scheduler", "Task Scheduler", "M"),
        ("design-twitter", "Design Twitter", "M"), ("find-median-from-data-stream", "Find Median from Data Stream", "H")],
    "backtracking": [
        ("subsets", "Subsets", "M"), ("combination-sum", "Combination Sum", "M"), ("permutations", "Permutations", "M"),
        ("subsets-ii", "Subsets II", "M"), ("combination-sum-ii", "Combination Sum II", "M"), ("word-search", "Word Search", "M"),
        ("palindrome-partitioning", "Palindrome Partitioning", "M"),
        ("letter-combinations-of-a-phone-number", "Letter Combinations of a Phone Number", "M"), ("n-queens", "N-Queens", "H")],
    "graphs": [
        ("number-of-islands", "Number of Islands", "M"), ("clone-graph", "Clone Graph", "M"),
        ("max-area-of-island", "Max Area of Island", "M"), ("pacific-atlantic-water-flow", "Pacific Atlantic Water Flow", "M"),
        ("surrounded-regions", "Surrounded Regions", "M"), ("rotting-oranges", "Rotting Oranges", "M"),
        ("course-schedule", "Course Schedule", "M"), ("course-schedule-ii", "Course Schedule II", "M"),
        ("redundant-connection", "Redundant Connection", "M"), ("word-ladder", "Word Ladder", "H")],
    "advanced graphs": [
        ("network-delay-time", "Network Delay Time", "M"),
        ("min-cost-to-connect-all-points", "Min Cost to Connect All Points", "M"),
        ("cheapest-flights-within-k-stops", "Cheapest Flights Within K Stops", "M"),
        ("reconstruct-itinerary", "Reconstruct Itinerary", "H"), ("swim-in-rising-water", "Swim in Rising Water", "H")],
    "1-d dynamic programming": [
        ("climbing-stairs", "Climbing Stairs", "E"), ("min-cost-climbing-stairs", "Min Cost Climbing Stairs", "E"),
        ("house-robber", "House Robber", "M"), ("house-robber-ii", "House Robber II", "M"),
        ("longest-palindromic-substring", "Longest Palindromic Substring", "M"),
        ("palindromic-substrings", "Palindromic Substrings", "M"), ("decode-ways", "Decode Ways", "M"),
        ("coin-change", "Coin Change", "M"), ("maximum-product-subarray", "Maximum Product Subarray", "M"),
        ("word-break", "Word Break", "M"), ("longest-increasing-subsequence", "Longest Increasing Subsequence", "M"),
        ("partition-equal-subset-sum", "Partition Equal Subset Sum", "M")],
    "2-d dynamic programming": [
        ("unique-paths", "Unique Paths", "M"), ("longest-common-subsequence", "Longest Common Subsequence", "M"),
        ("best-time-to-buy-and-sell-stock-with-cooldown", "Best Time to Buy and Sell Stock with Cooldown", "M"),
        ("coin-change-ii", "Coin Change II", "M"), ("target-sum", "Target Sum", "M"),
        ("interleaving-string", "Interleaving String", "M"), ("edit-distance", "Edit Distance", "M"),
        ("longest-increasing-path-in-a-matrix", "Longest Increasing Path in a Matrix", "H")],
    "greedy": [
        ("maximum-subarray", "Maximum Subarray", "M"), ("jump-game", "Jump Game", "M"), ("jump-game-ii", "Jump Game II", "M"),
        ("gas-station", "Gas Station", "M"), ("hand-of-straights", "Hand of Straights", "M"),
        ("merge-triplets-to-form-target-triplet", "Merge Triplets to Form Target Triplet", "M"),
        ("partition-labels", "Partition Labels", "M"), ("valid-parenthesis-string", "Valid Parenthesis String", "M")],
    "intervals": [
        ("insert-interval", "Insert Interval", "M"), ("merge-intervals", "Merge Intervals", "M"),
        ("non-overlapping-intervals", "Non-overlapping Intervals", "M"),
        ("minimum-interval-to-include-each-query", "Minimum Interval to Include Each Query", "H")],
    "math & geometry": [
        ("happy-number", "Happy Number", "E"), ("plus-one", "Plus One", "E"), ("rotate-image", "Rotate Image", "M"),
        ("spiral-matrix", "Spiral Matrix", "M"), ("set-matrix-zeroes", "Set Matrix Zeroes", "M"), ("powx-n", "Pow(x, n)", "M"),
        ("multiply-strings", "Multiply Strings", "M")],
    "bit manipulation": [
        ("single-number", "Single Number", "E"), ("number-of-1-bits", "Number of 1 Bits", "E"),
        ("counting-bits", "Counting Bits", "E"), ("reverse-bits", "Reverse Bits", "E"), ("missing-number", "Missing Number", "E"),
        ("sum-of-two-integers", "Sum of Two Integers", "M")],
    "sql": [
        ("combine-two-tables", "Combine Two Tables", "E"), ("duplicate-emails", "Duplicate Emails", "E"),
        ("customers-who-never-order", "Customers Who Never Order", "E"),
        ("employees-earning-more-than-their-managers", "Employees Earning More Than Their Managers", "E"),
        ("rising-temperature", "Rising Temperature", "E"), ("second-highest-salary", "Second Highest Salary", "M"),
        ("nth-highest-salary", "Nth Highest Salary", "M"), ("rank-scores", "Rank Scores", "M"),
        ("consecutive-numbers", "Consecutive Numbers", "M"), ("department-highest-salary", "Department Highest Salary", "M"),
        ("department-top-three-salaries", "Department Top Three Salaries", "H"), ("trips-and-users", "Trips and Users", "H"),
        ("human-traffic-of-stadium", "Human Traffic of Stadium", "H")],
}
ORDER = list(BANK)
TARGET_MIN = {"E": 15, "M": 30, "H": 45}
ALIASES = {  # words a prep guide may use -> our patterns
    "array": "arrays & hashing", "hash": "arrays & hashing", "string": "arrays & hashing", "two pointer": "two pointers",
    "sliding": "sliding window", "stack": "stack", "queue": "stack", "binary search": "binary search",
    "linked": "linked list", "tree": "trees", "bst": "trees", "trie": "tries", "heap": "heap / priority queue",
    "priority": "heap / priority queue", "backtrack": "backtracking", "recursion": "backtracking", "graph": "graphs",
    "bfs": "graphs", "dfs": "graphs", "topological": "graphs", "union find": "graphs", "dijkstra": "advanced graphs",
    "shortest path": "advanced graphs", "dynamic programming": "1-d dynamic programming", "dp": "1-d dynamic programming",
    "2-d": "2-d dynamic programming", "greedy": "greedy", "interval": "intervals", "matrix": "math & geometry",
    "math": "math & geometry", "bit": "bit manipulation", "sql": "sql", "window function": "sql", "join": "sql",
}


def to_patterns(text: str) -> list[str]:
    out = []
    low = (text or "").lower()
    for k, v in ALIASES.items():
        if re.search(r"\b" + re.escape(k), low) and v not in out:
            out.append(v)
    return out


def _state(cfg: Config) -> dict:
    p = cfg.jobs_dir / "practice.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"log": {}, "today": {}}


def _save(cfg: Config, st: dict) -> None:
    write_atomic(cfg.jobs_dir / "practice.json", json.dumps(st, indent=1))


def _all() -> dict[str, tuple[str, str, str]]:
    return {slug: (pat, title, diff) for pat, items in BANK.items() for slug, title, diff in items}


def link(slug: str) -> str:
    return f"https://leetcode.com/problems/{slug}/"


def find(text: str, today_list: list[str] | None = None) -> str:
    """A slug from a slug, a title, a LeetCode link, or a number in today's list."""
    t = (text or "").strip().lower()
    if t.isdigit() and today_list and 1 <= int(t) <= len(today_list):
        return today_list[int(t) - 1]
    m = re.search(r"leetcode\.com/problems/([a-z0-9-]+)", t)
    if m:
        return m.group(1)
    slug = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    allp = _all()
    if slug in allp:
        return slug
    for s, (_, title, _) in allp.items():
        if re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") == slug:
            return s
    return slug  # a problem outside the list still gets logged


def due_reviews(st: dict, on: date) -> list[str]:
    return sorted((s for s, v in st.get("log", {}).items() if v.get("next") and v["next"] <= on.isoformat()),
                  key=lambda s: st["log"][s]["next"])


@locks_jobs
def today(cfg: Config, focus: list[str] | None = None, n: int = 2, on: date | None = None) -> list[str]:
    """Today's problems: reviews that are due, then new ones from the focus patterns (an upcoming interview's), then
    the pattern you've covered least, easy first. Stable for the day once picked."""
    on = on or date.today()
    st = _state(cfg)
    if st.get("today", {}).get("date") == on.isoformat() and len(st["today"].get("slugs", [])) >= n:
        return st["today"]["slugs"][:n]
    picks = due_reviews(st, on)[:n]
    seen = set(st.get("log", {}))
    pats = [p for p in (focus or []) if p in BANK]
    done_by = {p: sum(1 for s, _, _ in BANK[p] if s in seen) for p in ORDER}
    pats += sorted((p for p in ORDER if p not in pats and (p != "sql" or cfg_wants_sql(cfg))),
                   key=lambda p: (done_by[p] / len(BANK[p]), ORDER.index(p)))
    for p in pats:
        for slug, _, diff in sorted(BANK[p], key=lambda x: "EMH".index(x[2])):
            if len(picks) >= n:
                break
            if slug not in seen and slug not in picks:
                picks.append(slug)
        if len(picks) >= n:
            break
    st["today"] = {"date": on.isoformat(), "slugs": picks}
    _save(cfg, st)
    return picks


def cfg_wants_sql(cfg: Config) -> bool:
    """SQL problems join the rotation when data roles are in play (a Data base resume exists)."""
    return (cfg.data_dir / "ryan_resume_data.tex").exists()


@locks_jobs
def log(cfg: Config, slug: str, result: str, mins: int | None, on: date | None = None) -> dict:
    """result: solved | hint | failed. Sets the next review: failed 2 days, hint 4, slow 7, fast 21, then 60."""
    on = on or date.today()
    st = _state(cfg)
    rec = st.setdefault("log", {}).setdefault(slug, {"history": []})
    diff = _all().get(slug, ("", "", "M"))[2]
    rec["history"].append({"date": on.isoformat(), "result": result, "mins": mins})
    fast_before = sum(1 for h in rec["history"][:-1] if h["result"] == "solved")
    if result == "failed":
        days = 2
    elif result == "hint":
        days = 4
    elif mins and mins > TARGET_MIN[diff]:
        days = 7
    else:
        days = 60 if fast_before else 21
    rec["next"] = (on + timedelta(days=days)).isoformat()
    _save(cfg, st)
    return {"next_days": days, "times": len(rec["history"])}


def stats(cfg: Config) -> list[tuple[str, int, int, int]]:
    """(pattern, attempted, solved without help, total in list)."""
    st = _state(cfg)
    out = []
    for p in ORDER:
        att = [s for s, _, _ in BANK[p] if s in st.get("log", {})]
        clean = [s for s in att if st["log"][s]["history"][-1]["result"] == "solved"]
        out.append((p, len(att), len(clean), len(BANK[p])))
    return out


def describe(slug: str) -> str:
    pat, title, diff = _all().get(slug, ("other", slug.replace("-", " ").title(), "M"))
    return f"{title} ({ {'E': 'easy', 'M': 'medium', 'H': 'hard'}[diff] }, {pat}): {link(slug)}"
