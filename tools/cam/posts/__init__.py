"""Post-processors: one per controller dialect, behind cam.posts.base.Post.

    from cam import posts
    text = posts.get("haas").write(program)

grbl wraps cam.gcode.write (the router path, unchanged); haas writes Haas mill programs.
"""
from __future__ import annotations

from cam.posts.base import (CYCLES, UNITS, WORK_OFFSETS, Arc, Drill, Move, Post, PostError, Program,
                            Speed, ToolBlock, validate)
from cam.posts.grbl import GrblPost
from cam.posts.haas import HaasPost

POSTS: dict[str, Post] = {"grbl": GrblPost(), "haas": HaasPost()}


def get(name: str) -> Post:
    try:
        return POSTS[name]
    except KeyError:
        raise PostError(f"no post {name!r}; one of {', '.join(POSTS)}") from None


__all__ = ["CYCLES", "POSTS", "UNITS", "WORK_OFFSETS", "Arc", "Drill", "Move", "Post", "PostError", "Program",
           "Speed", "ToolBlock", "get", "validate"]
