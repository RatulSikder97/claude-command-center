"""Left sidebar: searchable, grouped project tree with live agent counts."""

from __future__ import annotations

import time
from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Input, Tree

from ...models import Agent, AgentStatus, Project


@dataclass(frozen=True, slots=True)
class Scope:
    """What the dashboard is filtered to."""

    kind: str  # all | pinned | office | personal | unassigned | project | account
    project_id: int | None = None
    account: str | None = None

    def matches(self, agent: Agent, projects: dict[int, Project]) -> bool:
        if self.kind in ("all", "accounts", "add_account", "manage_accounts"):
            return True
        if self.kind == "account":
            return agent.account == self.account
        if self.kind == "unassigned":
            return agent.project_id is None
        if agent.project_id is None:
            return False
        if self.kind == "project":
            return agent.project_id == self.project_id
        proj = projects.get(agent.project_id)
        if proj is None:
            return False
        if self.kind == "pinned":
            return proj.pinned
        return proj.group == self.kind


ALL = Scope("all")


class ProjectSidebar(Vertical):
    class AddAccount(Message):
        """The user picked "+ add account"."""

    class ManageAccount(Message):
        """Enter on an account (``name``), or "manage accounts" (``None``)."""

        def __init__(self, name: str | None) -> None:
            self.name = name
            super().__init__()

    class ScopeChanged(Message):
        def __init__(self, scope: Scope) -> None:
            self.scope = scope
            super().__init__()

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.scope: Scope = ALL
        self._signature: tuple | None = None
        self._projects: list[Project] = []
        self._agents: list[Agent] = []
        self._accounts: list[tuple[str, str, str]] = []
        self._collapsed: set[str] = set()
        self._settling: Scope | None = None  # scope a rebuild is restoring
        self._settling_until = 0.0
        self._highlighted_at: tuple[Scope | None, float] = (None, 0.0)

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Search projects…", id="project-search")
        tree: Tree[Scope] = Tree("Projects", id="project-tree")
        tree.show_root = False
        tree.guide_depth = 2
        yield tree

    @property
    def tree(self) -> Tree[Scope]:
        return self.query_one("#project-tree", Tree)

    @property
    def search_input(self) -> Input:
        return self.query_one("#project-search", Input)

    @property
    def selected_project_id(self) -> int | None:
        node = self.tree.cursor_node
        if node is not None and node.data is not None and node.data.kind == "project":
            return node.data.project_id
        return self.scope.project_id if self.scope.kind == "project" else None

    # ------------------------------------------------------------ update
    def update_data(self, projects: list[Project], agents: list[Agent],
                    accounts: list[tuple[str, str, str]] | None = None) -> None:
        """``accounts``: (name, icon, provider) — shown as a group when > 1."""
        self._projects, self._agents = projects, agents
        self._accounts = accounts or []
        self._rebuild()

    def select_scope(self, scope: Scope) -> None:
        """Programmatic selection (command palette): move the cursor there too."""
        self.scope = scope
        self._rebuild(force=True, prefer_scope=True)

    def _rebuild(self, force: bool = False, prefer_scope: bool = False) -> None:
        q = self.search_input.value.strip().lower() if self.is_mounted else ""
        projects = [p for p in self._projects
                    if not q or q in p.name.lower() or q in p.path.lower()]
        active: dict[int | None, int] = {}
        attention: dict[int | None, int] = {}
        for a in self._agents:
            if a.status.is_active:
                active[a.project_id] = active.get(a.project_id, 0) + 1
            if a.status in (AgentStatus.PERMISSION, AgentStatus.WAITING):
                attention[a.project_id] = attention.get(a.project_id, 0) + 1
        unassigned = sum(1 for a in self._agents if a.project_id is None)
        acc_active: dict[str | None, int] = {}
        acc_att: dict[str | None, int] = {}
        acc_total: dict[str | None, int] = {}
        for a in self._agents:
            acc_total[a.account] = acc_total.get(a.account, 0) + 1
            if a.status.is_active:
                acc_active[a.account] = acc_active.get(a.account, 0) + 1
            if a.status in (AgentStatus.PERMISSION, AgentStatus.WAITING):
                acc_att[a.account] = acc_att.get(a.account, 0) + 1
        sig = (
            tuple(self._accounts),
            tuple(sorted((str(k), v) for k, v in acc_active.items())),
            tuple(sorted((str(k), v) for k, v in acc_att.items())),
            tuple(sorted((str(k), v) for k, v in acc_total.items())),
            q,
            tuple((p.id, p.name, p.group, p.pinned, p.account) for p in projects),
            tuple(sorted(active.items(), key=lambda kv: str(kv[0]))),
            tuple(sorted(attention.items(), key=lambda kv: str(kv[0]))),
            unassigned,
            self.app.theme,
        )
        if sig == self._signature and not force:
            return
        self._signature = sig
        colors = self.app.styler.colors  # type: ignore[attr-defined]  # CommandCenterApp

        def label(name: str, pid: int | None = None, count: int | None = None,
                  att: int = 0, bold: bool = False) -> Text:
            t = Text(name, style="bold" if bold else "")
            if count:
                t.append(f"  ●{count}", style=colors[AgentStatus.RUNNING])
            if att:
                t.append(f" ▲{att}", style=colors[AgentStatus.PERMISSION])
            return t

        tree = self.tree
        for node in tree.root.children:  # remember what the user collapsed
            if isinstance(node.data, Scope) and node.allow_expand:
                (self._collapsed.discard if node.is_expanded else self._collapsed.add)(
                    node.data.kind)
        if prefer_scope or tree.cursor_node is None:
            keep = self.scope
        else:
            keep = tree.cursor_node.data
        tree.clear()
        total_active = sum(v for k, v in active.items())
        total_att = sum(attention.values())
        cursor_target = None

        icons = {name: (icon, provider) for name, icon, provider in self._accounts}

        def add_leaf(parent, p: Project):
            nonlocal cursor_target
            name = Text(p.name)
            if p.account and p.account in icons:  # its own account, right after the name
                icon, provider = icons[p.account]  # (counts may be cut on narrow panels)
                short = p.account if len(p.account) <= 6 else p.account[:5] + "…"
                name.append(f" {icon}{short}", style=(
                    colors[AgentStatus.PERMISSION] if provider == "claude"
                    else colors[AgentStatus.RUNNING]))
            text = label("", p.id, active.get(p.id), attention.get(p.id, 0))
            text = Text.assemble(name, text)
            node = parent.add_leaf(text, data=Scope("project", p.id))
            if keep == node.data and cursor_target is None:
                cursor_target = node

        root = tree.root
        all_node = root.add_leaf(label(f"All projects ({len(projects)})", None, total_active,
                                       total_att, True), data=ALL)
        if keep == ALL:
            cursor_target = all_node
        sections = [
            ("★ Pinned", "pinned", [p for p in projects if p.pinned]),
            ("Office", "office", [p for p in projects if p.group == "office"]),
            ("Personal", "personal", [p for p in projects if p.group == "personal"]),
        ]
        for title, kind, items in sections:
            cnt = sum(active.get(p.id, 0) for p in items)
            att = sum(attention.get(p.id, 0) for p in items)
            node = root.add(label(f"{title} ({len(items)})", None, cnt, att, True),
                            data=Scope(kind), expand=kind not in self._collapsed)
            if keep == node.data:
                cursor_target = node
            for p in items:
                add_leaf(node, p)
        if self._accounts:
            node = root.add(label(f"Accounts ({len(self._accounts)})", None,
                                  sum(acc_active.values()), sum(acc_att.values()), True),
                            data=Scope("accounts"), expand="accounts" not in self._collapsed)
            if keep == node.data:
                cursor_target = node
            for name, icon, provider in self._accounts:
                color = (colors[AgentStatus.PERMISSION] if provider == "claude"
                         else colors[AgentStatus.RUNNING])
                t = Text()
                t.append(f"{icon} ", style=color)
                t.append(name)
                t.append(f" {acc_total.get(name, 0)}", style="dim")
                if acc_active.get(name):
                    t.append(f"  ●{acc_active[name]}", style=colors[AgentStatus.RUNNING])
                if acc_att.get(name):
                    t.append(f" ▲{acc_att[name]}", style=colors[AgentStatus.PERMISSION])
                leaf = node.add_leaf(t, data=Scope("account", account=name))
                if keep == leaf.data and cursor_target is None:
                    cursor_target = leaf
            add = Text()
            add.append("+ ", style=f"bold {colors[AgentStatus.PLANNING]}")
            add.append("add account", style="dim")
            node.add_leaf(add, data=Scope("add_account"))
            manage = Text()
            manage.append("⚙ ", style=f"bold {colors[AgentStatus.PLANNING]}")
            manage.append("manage accounts", style="dim")
            node.add_leaf(manage, data=Scope("manage_accounts"))
        if unassigned:
            node = root.add_leaf(label(f"Unregistered dirs ({unassigned})", None,
                                       active.get(None), attention.get(None, 0), True),
                                 data=Scope("unassigned"))
            if keep == node.data:
                cursor_target = node
        if cursor_target is not None:
            # tree.clear() parks the cursor on the first row and fires highlight
            # events for it; ignore those until the cursor is back on ``keep``
            self._settling = keep
            self._settling_until = time.monotonic() + 0.5  # never swallow real input
            self.call_after_refresh(tree.move_cursor, cursor_target)
        else:
            self._settling = None

    # ------------------------------------------------------------ events
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "project-search":
            self._rebuild(force=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "project-search":
            self.tree.focus()

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        data = event.node.data
        if not isinstance(data, Scope):
            return
        if data.kind == "add_account":
            self.post_message(self.AddAccount())
        elif data.kind == "manage_accounts":
            self.post_message(self.ManageAccount(None))
        elif data.kind == "account":
            # a click both highlights and selects: the first click only filters;
            # Enter, or clicking it again, opens its manager
            scope, at = self._highlighted_at
            if scope == data and time.monotonic() - at < 0.3:
                return
            self.post_message(self.ManageAccount(data.account))

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        data = event.node.data
        if self._settling is not None and time.monotonic() > self._settling_until:
            self._settling = None
        if self._settling is not None:  # a rebuild is restoring the cursor
            if data == self._settling:
                self._settling = None
            return
        if isinstance(data, Scope) and data != self.scope:
            self._highlighted_at = (data, time.monotonic())
            self.scope = data
            self.post_message(self.ScopeChanged(data))
