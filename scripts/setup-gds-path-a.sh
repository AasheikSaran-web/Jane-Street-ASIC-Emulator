#!/usr/bin/env bash
# setup-gds-path-a.sh
#
# Automates the Path A (CI-driven) RTL-to-GDS setup for this Tiny Tapeout
# project, per docs/skill.md §6. Path A means: GitHub Actions
# (.github/workflows/gds.yaml, TinyTapeout/tt-gds-action@ttihp26b) runs the
# full synthesis -> place-and-route -> STA -> GDS flow on every push, so no
# local Docker/LibreLane install is required.
#
# Usage:
#   bash scripts/setup-gds-path-a.sh      (recommended)
#   source scripts/setup-gds-path-a.sh    (also fine — no `exit` calls here,
#                                           so this will not kill your shell)
#
# What it does automatically (best-effort, requires `gh` CLI authenticated
# for the git-remote/Pages steps):
#   1. Confirms the gds workflow file exists.
#   2. Creates+pushes a GitHub remote if one isn't set (interactive prompt).
#   3. Enables GitHub Pages (build via Actions) for the `viewer` job.
#   4. Checks info.yaml for blank/default fields that block a real run.
#   5. Cross-checks test/Makefile PROJECT_SOURCES against info.yaml.
#   6. Warns if src/project.v is still the stock template.
#
# What it does NOT do (still manual, intentionally):
#   - Writing the title/author/description text in info.yaml.
#   - Deciding tiles size beyond flagging the default.
#   - Writing any protocol RTL.
#   - git add/commit/push of your own RTL changes.

setup_gds_path_a() {
  local repo_root
  repo_root="$(git rev-parse --show-toplevel 2>/dev/null)"
  if [[ -z "$repo_root" ]]; then
    echo "[setup-gds] Not inside a git repo. cd into protocol-emulator-asic and re-run."
    return 1
  fi
  (cd "$repo_root" && _setup_gds_path_a_impl)
}

_setup_gds_path_a_impl() {
  echo "== Tiny Tapeout RTL-to-GDS setup: Path A (CI-driven) =="
  echo

  # 1. Workflow file present
  if [[ -f .github/workflows/gds.yaml ]]; then
    echo "[ok]   .github/workflows/gds.yaml present"
  else
    echo "[fail] .github/workflows/gds.yaml missing — Path A cannot run without it."
  fi

  # 2. Git remote
  if git remote get-url origin >/dev/null 2>&1; then
    echo "[ok]   git remote 'origin' -> $(git remote get-url origin)"
  else
    echo "[todo] No git remote 'origin' set."
    if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
      read -r -p "       Create a new GitHub repo and push now? [y/N] " ans
      if [[ "$ans" =~ ^[Yy]$ ]]; then
        read -r -p "       Repo name [protocol-emulator-asic]: " reponame
        reponame="${reponame:-protocol-emulator-asic}"
        if gh repo create "$reponame" --public --source=. --remote=origin --push; then
          echo "[ok]   Repo created and pushed."
        else
          echo "[fail] gh repo create failed — set up the remote manually:"
          echo "         git remote add origin git@github.com:<you>/<repo>.git"
          echo "         git push -u origin main"
        fi
      else
        echo "       Skipped. Add manually when ready:"
        echo "         git remote add origin git@github.com:<you>/<repo>.git"
        echo "         git push -u origin main"
      fi
    else
      echo "       'gh' CLI not installed/authenticated. Add manually:"
      echo "         git remote add origin git@github.com:<you>/<repo>.git"
      echo "         git push -u origin main"
      echo "       (optional) install+auth gh to let this script automate it: gh auth login"
    fi
  fi

  # 3. GitHub Pages (best-effort via gh api)
  echo
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1 && git remote get-url origin >/dev/null 2>&1; then
    local slug
    slug="$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null)"
    if [[ -n "$slug" ]]; then
      if gh api "repos/$slug/pages" >/dev/null 2>&1; then
        echo "[ok]   GitHub Pages already enabled for $slug"
      else
        echo "[todo] Enabling GitHub Pages (build via Actions) for $slug ..."
        if gh api -X POST "repos/$slug/pages" -f "build_type=workflow" >/dev/null 2>&1; then
          echo "[ok]   GitHub Pages enabled."
        else
          echo "[fail] Could not enable Pages via API. Enable manually:"
          echo "         Repo Settings -> Pages -> Build and deployment -> Source: GitHub Actions"
        fi
      fi
    fi
  else
    echo "[info] Skipping Pages automation (needs 'gh' authenticated + a remote)."
    echo "       Manual: repo Settings -> Pages -> Build and deployment -> Source: GitHub Actions"
  fi

  # 4. info.yaml sanity checks
  echo
  echo "-- info.yaml checks --"
  if [[ -f info.yaml ]]; then
    grep -q 'title:[[:space:]]*""' info.yaml && echo "[todo] title is blank"
    grep -q 'author:[[:space:]]*""' info.yaml && echo "[todo] author is blank"
    grep -q 'top_module:[[:space:]]*"tt_um_example"' info.yaml && \
      echo "[todo] top_module is still default 'tt_um_example' — must start with tt_um_ and be globally unique (include your github username)"
    grep -q 'tiles:[[:space:]]*"1x1"' info.yaml && \
      echo "[todo] tiles is still default '1x1' — confirmed competition limit is 6x4; bump this once your design needs more than one tile"
    local src_count
    src_count="$(grep -cE '^\s*-\s*"' info.yaml)"
    if grep -qE '^\s*-\s*"project\.v"\s*$' info.yaml && [[ "$src_count" -eq 1 ]]; then
      echo "[todo] source_files only lists project.v — add every .v file you create under src/"
    fi
    echo "[ok]   info.yaml present, $src_count source file(s) listed"
  else
    echo "[fail] info.yaml not found at repo root."
  fi

  # 5. Makefile PROJECT_SOURCES cross-check
  echo
  if [[ -f test/Makefile ]]; then
    local mk_sources
    mk_sources="$(grep -E '^PROJECT_SOURCES' test/Makefile | sed 's/.*= *//')"
    echo "-- test/Makefile PROJECT_SOURCES = $mk_sources"
    echo "   Confirm this matches info.yaml's source_files list exactly — the"
    echo "   template requires updating both when you add a source file."
  fi

  # 6. Stock-template check
  echo
  if grep -q 'assign uo_out  = ui_in + uio_in' src/project.v 2>/dev/null; then
    echo "[info] src/project.v is still the stock template (uo_out = ui_in + uio_in)."
    echo "       A CI run right now will synthesize that, not real protocol RTL."
  else
    echo "[ok]   src/project.v no longer matches the stock template."
  fi

  echo
  echo "== Done. Resolve any [todo]/[fail] lines above before trusting a CI run. =="
}

setup_gds_path_a
