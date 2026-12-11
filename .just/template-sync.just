# Template synchronization recipes - v5.2
# Enables safe updates from template-repo while preserving local customizations
#
# See RELEASE_NOTES.md for detailed history

# Generate versioned checksums from git history (template-repo only)
[group('Template Maintenance')]
checksums_generate:
    #!/usr/bin/env bash
    set -euo pipefail

    # clean_template removes the generator script from derived repos
    # (#465): without it there is nothing to run, and forcing the run
    # past the prompt would mint a bogus CHECKSUMS.json from a history
    # with no vX.Y tokens - undoing the #448 cleanup. Informational
    # exit like the template_sync_test guard (#346), not a prompt
    # into a failure
    if [[ ! -f ".just/lib/generate_checksums.sh" ]]; then
        echo "{{YELLOW}}checksums_generate is only available in template-repo{{NORMAL}}"
        echo "clean_template removed .just/lib/generate_checksums.sh from this derived repo"
        exit 0
    fi

    # Validate we're in template-repo
    if ! grep -q "fini-net/template-repo" .repo.toml 2>/dev/null; then
        echo "{{YELLOW}}Warning: This recipe is intended for template-repo{{NORMAL}}"
        echo "Are you sure you want to generate checksums? (y/N)"
        read -r response
        if [[ ! "$response" =~ ^[Yy]$ ]]; then
            echo "Aborted"
            exit 0
        fi
    fi

    echo "{{BLUE}}Generating checksums from git history...{{NORMAL}}"

    if ! .just/lib/generate_checksums.sh > .just/CHECKSUMS.json.tmp; then
        echo "{{RED}}Error: Checksum generation failed{{NORMAL}}"
        rm -f .just/CHECKSUMS.json.tmp
        exit 1
    fi

    mv .just/CHECKSUMS.json.tmp .just/CHECKSUMS.json

    # Show summary
    file_count=$(jq '.files | length' .just/CHECKSUMS.json)
    echo "{{GREEN}}Generated .just/CHECKSUMS.json{{NORMAL}}"
    echo "Tracked files: $file_count"

# Update .just modules from template-repo (derived repos only)
[group('Template Maintenance')]
update_from_template:
    #!/usr/bin/env bash
    set -euo pipefail

    # Prevent running in template-repo itself
    if grep -q "fini-net/template-repo" .repo.toml 2>/dev/null; then
        echo "{{RED}}Error: Cannot run update_from_template in template-repo itself{{NORMAL}}"
        echo "Use 'just checksums_generate' to update the manifest"
        exit 1
    fi

    .just/lib/template_update.sh

# Verify local .just files against template versions
[group('Testing/Automation')]
checksums_verify:
    #!/usr/bin/env bash
    set -euo pipefail

    TEMPLATE_URL="https://raw.githubusercontent.com/fini-net/template-repo/main"
    MANIFEST_FILE=$(mktemp)

    # shellcheck source=.just/lib/common.sh
    source .just/lib/common.sh

    # shellcheck disable=SC2329  # cleanup is invoked via trap
    cleanup() {
        rm -f "$MANIFEST_FILE"
    }
    trap cleanup EXIT

    echo "{{BLUE}}Fetching manifest...{{NORMAL}}"
    if ! curl -sSL -f "$TEMPLATE_URL/.just/CHECKSUMS.json" -o "$MANIFEST_FILE" 2>/dev/null; then
        echo "{{RED}}Error: Failed to fetch manifest{{NORMAL}}"
        exit 1
    fi

    echo
    echo "Checking local files (.just/*.just and .just/lib/*.sh, .just/lib/*.awk):"

    all_match=true

    # NUL-delimited so keys with embedded newlines stay intact for
    # validate_filepath to reject
    while IFS= read -r -d '' filepath; do
        # Skip unsafe manifest paths before any filesystem use (#347)
        if ! validate_filepath "$filepath"; then
            safe_filepath=$(sanitize_for_display "$filepath")
            echo "  {{RED}}✗{{NORMAL}} $safe_filepath - invalid path in manifest, skipping"
            all_match=false
            continue
        fi

        if [[ ! -f "$filepath" ]]; then
            # Check if this is a cleaned file (or under a cleaned directory)
            if jq -e --arg fp "$filepath" '.cleaned_files // [] | any(. as $p | ($fp | startswith($p + "/")) or ($fp == $p))' "$MANIFEST_FILE" >/dev/null 2>&1; then
                echo "  {{BLUE}}⊘{{NORMAL}} $filepath - removed by clean_template"
            else
                echo "  {{YELLOW}}⊘{{NORMAL}} $filepath - not present locally"
                all_match=false
            fi
            continue
        fi

        local_sum=$(compute_checksum "$filepath")
        versions_json=$(jq -r --arg fp "$filepath" '.files[$fp].versions // []' "$MANIFEST_FILE")

        # Check if matches any known version
        match_found=false
        matched_version=""
        is_latest=false

        while IFS=$'\t' read -r known_sum known_ver known_latest; do
            if [[ "$local_sum" == "$known_sum" ]]; then
                match_found=true
                # Use placeholder "-" for empty version, convert back to empty
                matched_version="${known_ver//-/}"
                [[ "$known_latest" == "true" ]] && is_latest=true
                break
            fi
        done < <(echo "$versions_json" | jq -r '.[] | "\(.checksum)\t\(if .version == "" then "-" else .version end)\t\(.is_latest)"')

        if [[ "$match_found" == false ]]; then
            echo "  {{YELLOW}}⚠{{NORMAL}} $filepath - local modifications detected"
            all_match=false
        elif [[ "$is_latest" == true ]]; then
            echo "  {{GREEN}}✓{{NORMAL}} $filepath - at latest${matched_version:+ ($matched_version)}"
        else
            echo "  {{BLUE}}⬆{{NORMAL}} $filepath - update available${matched_version:+ (current: $matched_version)}"
            all_match=false
        fi
    done < <(jq -j '.files | keys[] | . + "\u0000"' "$MANIFEST_FILE")

    echo
    if [[ "$all_match" == true ]]; then
        echo "{{GREEN}}All files are at latest template versions{{NORMAL}}"
        exit 0
    else
        echo "{{YELLOW}}Some files differ from template{{NORMAL}}"
        echo "Run 'just update_from_template' to update"
        exit 1
    fi

# [positional-arguments] keeps this recipe self-contained in derived
# repos, whose root justfile lacks `set positional-arguments` (#367)
# Show diff between local and latest template version
[group('Template Maintenance')]
[positional-arguments]
checksums_diff filepath:
    #!/usr/bin/env bash
    set -euo pipefail

    TEMPLATE_URL="https://raw.githubusercontent.com/fini-net/template-repo/main"
    temp_file=$(mktemp)
    filepath="$1"

    # shellcheck source=.just/lib/common.sh
    source .just/lib/common.sh

    cleanup() {
        rm -f "$temp_file"
    }
    trap cleanup EXIT

    # The sync system only manages the .just/ tree; keep user-supplied
    # paths consistent with the manifest-path gate (#347)
    if ! validate_filepath "$filepath"; then
        safe_filepath=$(sanitize_for_display "$filepath")
        echo "{{RED}}Error: Invalid filepath: $safe_filepath{{NORMAL}}"
        echo "Path must be inside .just/ with no traversal or odd characters"
        exit 1
    fi

    if [[ ! -f "$filepath" ]]; then
        echo "{{RED}}Error: Local file not found: $filepath{{NORMAL}}"
        exit 1
    fi

    echo "{{BLUE}}Fetching latest template version...{{NORMAL}}"
    if ! curl -sSL -f "$TEMPLATE_URL/$filepath" -o "$temp_file" 2>/dev/null; then
        echo "{{RED}}Error: Failed to fetch template version{{NORMAL}}"
        exit 1
    fi

    echo
    diff -u "$filepath" "$temp_file" || true

# Audit that clean_template finished its job: every template-only file
# the manifest says clean_template removes is actually gone, the
# stale justfile import lines were stripped, .just/ is marked vendored
# in .gitattributes, and .github/SUPPORT.md points at this repo - then
# offer to fix whatever it found (one y/N prompt, all-or-nothing).
# Derived repos only; in template-repo every "debris" file exists on
# purpose, so the audit is refused with an informational exit there.
# Debris is legitimate and expected in some forks: one cleaned by an
# older template version (pre-#465 forks still carry
# generate_checksums.sh), or a .gitattributes replaced wholesale after
# the fork. reclean is the sweep that catches both, retroactively.
# Optional argument: path to a local CHECKSUMS.json to audit against
# instead of fetching the template's remote manifest (used by
# reclean_test fixtures).
# [positional-arguments] keeps this recipe self-contained in derived
# repos, whose root justfile lacks `set positional-arguments` (#367)
[group('Template Maintenance')]
[positional-arguments]
reclean manifest='':
    #!/usr/bin/env bash
    set -euo pipefail

    # shellcheck source=.just/lib/common.sh
    source .just/lib/common.sh
    # shellcheck source=.just/lib/repo_urls.sh
    source .just/lib/repo_urls.sh

    # Only meaningful in derived repos: in template-repo the
    # clean_template removal set is the product (informational exit,
    # same shape as template_sync_test, #346). The refusal matches the
    # [urls] values (parsed by repo_toml_org_repo) rather than a bare
    # substring grep, which also refused any fork that mentioned the
    # template in a .repo.toml comment and silently skipped its audit.
    # The origin remote is the fallback when cue cannot parse
    # .repo.toml, so a cue-less template-repo checkout is still refused
    if [[ "$(repo_toml_org_repo 2>/dev/null || echo '')" == "fini-net template-repo" ]] \
        || [[ "$(origin_org_repo 2>/dev/null || echo '')" == "fini-net template-repo" ]]; then
        echo "{{YELLOW}}reclean is only for derived repos{{NORMAL}}"
        echo "In template-repo the clean_template removal set is the product."
        exit 0
    fi

    MANIFEST_FILE=""
    # shellcheck disable=SC2329  # cleanup is invoked via trap
    cleanup() {
        # if-form, not [[ ... ]] && rm: under set -e a failing trap
        # body fires errexit inside the trap and overrides the exit
        # status the recipe chose (a declined-yet-clean exit 0 turned
        # into 1 in reclean_test before this was if-shaped)
        if [[ -n "$MANIFEST_FILE" ]]; then
            rm -f "$MANIFEST_FILE"
        fi
    }
    trap cleanup EXIT

    if [[ -n "${1:-}" ]]; then
        # Local manifest path (reclean_test fixtures); the audit logic
        # is identical either way
        if [[ ! -f "$1" ]]; then
            echo "{{RED}}Error: manifest file not found: $1{{NORMAL}}"
            exit 1
        fi
        MANIFEST_SOURCE="$1"
    else
        # The manifest is fetched from the template repo's main branch,
        # live, on purpose: the debris list must track the template's
        # current removal set (that is what catches forks cleaned by
        # older template versions), and the same trust already backs
        # update_from_template, which writes template-controlled files
        # into .just/ that the recipes then execute. reclean's extra
        # authority - rm under the charter prefixes - is what the
        # layered guards are for: validate_cleaned_path bounds the
        # paths, the directory allowlist bounds rm -rf, and
        # symlinked_parent bounds through-link action, so a hostile
        # manifest degrades into reporting noise, not deletion
        TEMPLATE_URL="https://raw.githubusercontent.com/fini-net/template-repo/main"
        MANIFEST_FILE=$(mktemp)
        MANIFEST_SOURCE="$MANIFEST_FILE"
        echo "{{BLUE}}Fetching template manifest...{{NORMAL}}"
        if ! curl -sSL -f "$TEMPLATE_URL/.just/CHECKSUMS.json" -o "$MANIFEST_FILE" 2>/dev/null; then
            echo "{{RED}}Error: Failed to fetch manifest{{NORMAL}}"
            exit 1
        fi
    fi

    echo
    echo "Auditing for template debris:"
    findings=0

    # --- Audit 1: cleaned files that still exist locally ---
    # The manifest's cleaned_files array is the authoritative removal
    # set (drift-guarded against the clean_template recipe at
    # generation time, #381), so this stays current even against
    # forks cleaned by older template versions. validate_cleaned_path
    # bounds the blast radius: entries outside the clean_template
    # charter are reported, never touched
    leftover_files=""
    declined=""
    # rm -rf on a remote-manifest path is the highest-stakes action
    # reclean takes, so a directory entry may only be removed when it
    # is on this explicit allowlist - the directory entries of the
    # CURRENT clean_template removal set (CLEANED_FILES has exactly
    # one, .just/test). Anything else directory-shaped - .just/lib,
    # a bare .github - is reported and never touched, so a drifted or
    # hostile manifest cannot turn one y/N into a tree wipe (Claude
    # review of #489). A future cleaned directory drifts loudly here:
    # it surfaces as declined, never as a silent skip
    readonly CLEANED_DIR_ALLOWLIST=(.just/test)
    # Exact-match membership, not a substring test, so the match stays
    # correct however the allowlist grows
    in_dir_allowlist() {
        local allowed
        for allowed in "${CLEANED_DIR_ALLOWLIST[@]}"; do
            [[ "$1" == "$allowed" ]] && return 0
        done
        return 1
    }
    # A symlinked parent makes rm act on the link target, outside this
    # repo; through-symlink paths are declined. Far-fetched - it needs
    # a hostile checkout, which can already edit the recipes - but the
    # check is one loop. Parents
    # only: the entry itself may be a symlink (rm removes the link,
    # never the target, and a dangling link at a cleaned path is
    # legitimate debris to report and remove)
    symlinked_parent() {
        local -a parts=()
        local i dir=""
        IFS='/' read -ra parts <<< "$1"
        for ((i = 0; i < ${#parts[@]} - 1; i += 1)); do
            if [[ -n "$dir" ]]; then
                dir+="/"
            fi
            dir+="${parts[$i]}"
            if [[ -L "$dir" ]]; then
                return 0
            fi
        done
        return 1
    }
    while IFS= read -r -d '' entry; do
        if ! validate_cleaned_path "$entry"; then
            safe_entry=$(sanitize_for_display "$entry")
            echo "  {{RED}}✗{{NORMAL}} $safe_entry - outside the clean_template removal charter, never touched"
            declined+="$entry"$'\n'
            continue
        fi
        # -L covers dangling symlinks, which -e misses: a leftover
        # broken link at a cleaned path is debris
        if [[ -e "$entry" || -L "$entry" ]]; then
            if symlinked_parent "$entry"; then
                echo "  {{RED}}✗{{NORMAL}} $entry - parent directory is a symlink, never touched"
                declined+="$entry"$'\n'
                continue
            fi
            if [[ -d "$entry" ]] && ! in_dir_allowlist "$entry"; then
                echo "  {{RED}}✗{{NORMAL}} $entry - directory outside the removal allowlist, never touched"
                declined+="$entry"$'\n'
                continue
            fi
            if [[ -d "$entry" ]]; then
                echo "  {{YELLOW}}⚠{{NORMAL}} $entry - template directory clean_template should have removed (will rm -rf)"
            else
                echo "  {{YELLOW}}⚠{{NORMAL}} $entry - template file clean_template should have removed"
            fi
            leftover_files+="$entry"$'\n'
            ((findings += 1))
        fi
    done < <(jq -j '.cleaned_files // [] | .[] | . + "\u0000"' "$MANIFEST_SOURCE")

    # --- Audit 2: leftover justfile import lines ---
    # Detection mirrors the two import strips _remove_template_files
    # performs, down to the same anchored, quoted pattern: just
    # import paths are quoted string literals, so requiring the
    # quotes keeps a user's own `import 'my-testing.just'` and
    # trailing-comment mentions of the template path out of the audit
    leftover_imports=""
    if [[ -f justfile ]]; then
        while IFS= read -r line; do
            echo "  {{YELLOW}}⚠{{NORMAL}} justfile: $line (clean_template should have stripped it)"
            leftover_imports+="$line"$'\n'
            ((findings += 1))
        done < <(grep -E "^[[:space:]]*import\??[[:space:]]+['\"]\.just/(testing|clean-template)\.just['\"]" justfile 2>/dev/null)
    fi

    # --- Audit 3: .just/** linguist-vendored in .gitattributes ---
    # The ** glob is required: fnmatch FNM_PATHNAME semantics mean a
    # single-star .just/* never crosses into .just/lib/
    # The value is anchored on both ends so a line that *un-vendors*
    # the tree (-linguist-vendored, linguist-vendored=false) cannot
    # read as vendored. Still a best-effort
    # textual match: `linguist-vendored=true` is valid gitattributes
    # syntax this does not credit (the failure mode is one harmless
    # duplicate appended line), and a later negating line such as
    # `.just/lib/** -linguist-vendored` is not detected - if exact
    # semantics matter, ask git itself (`git check-attr
    # linguist-vendored .just/lib/common.sh`)
    vendored_ok=false
    single_star=false
    if [[ -f .gitattributes ]]; then
        if grep -qE '^[[:space:]]*\.just/\*\*[[:space:]]+linguist-vendored([[:space:]]|$)' .gitattributes; then
            vendored_ok=true
        elif grep -qE '^[[:space:]]*\.just/\*[[:space:]]+linguist-vendored([[:space:]]|$)' .gitattributes; then
            single_star=true
        fi
    fi
    if [[ "$vendored_ok" == true ]]; then
        echo "  {{GREEN}}✓{{NORMAL}} .just/** marked linguist-vendored in .gitattributes"
    elif [[ "$single_star" == true ]]; then
        echo "  {{YELLOW}}⚠{{NORMAL}} .gitattributes marks .just/* (single star) vendored - that misses .just/lib/"
        ((findings += 1))
    else
        echo "  {{YELLOW}}⚠{{NORMAL}} .just/** not marked linguist-vendored in .gitattributes"
        ((findings += 1))
    fi

    # --- Audit 4: .github/SUPPORT.md still routing users at the template's tracker (#466) ---
    support_stale=false
    if [[ ! -f .github/SUPPORT.md ]]; then
        echo "  {{BLUE}}⊘{{NORMAL}} .github/SUPPORT.md not present - nothing to audit"
    elif grep -qF "fini-net/template-repo/issues" .github/SUPPORT.md; then
        echo "  {{YELLOW}}⚠{{NORMAL}} .github/SUPPORT.md still links to the template's issue tracker"
        support_stale=true
        ((findings += 1))
    else
        echo "  {{GREEN}}✓{{NORMAL}} .github/SUPPORT.md points at this repo"
    fi

    if [[ "$findings" -eq 0 ]]; then
        echo
        if [[ -n "$declined" ]]; then
            echo "{{YELLOW}}No debris found, but the manifest lists entries outside the audit charter - see above{{NORMAL}}"
            echo "{{YELLOW}}Declined entries are never touched, so this audit keeps exiting 1 until they are{{NORMAL}}"
            echo "{{YELLOW}}gone - remove them by hand, or report the manifest entries to the template repo{{NORMAL}}"
            exit 1
        fi
        echo "{{GREEN}}Clean - no template debris found{{NORMAL}}"
        exit 0
    fi

    echo
    echo "Found $findings issue(s)."
    echo "{{YELLOW}}Review each path above before answering: a file you re-added yourself (your own codecov.yml, for example) is indistinguishable from debris - answer n and remove real debris by hand if in doubt{{NORMAL}}"
    echo "Fix all of the above? (y/N)"
    response=""
    if ! read -r response; then
        response=""
    fi
    if [[ ! "$response" =~ ^[Yy]$ ]]; then
        echo "{{YELLOW}}Leaving everything as-is{{NORMAL}}"
        echo "Run 'just reclean' again and answer y to fix, or clean up by hand."
        exit 1
    fi

    # --- Fix (all-or-nothing; validate_cleaned_path already vetted
    # --- every path below, and declined entries are never touched) ---
    fixed=0
    unfixed=0

    if [[ -n "$leftover_files" ]]; then
        while IFS= read -r entry; do
            # <<<"$leftover_files" appends one newline to a string
            # that already ends in one, so an empty final line must
            # be skipped (rm -f "" succeeds and would misreport)
            [[ -n "$entry" ]] || continue
            # Re-validate at use time, not just audit time: the
            # prompt pause is a window in which a path can be
            # replaced by a symlink or a directory. A path that no
            # longer matches what the audit saw is never touched
            if symlinked_parent "$entry" \
                || { [[ -d "$entry" ]] && ! in_dir_allowlist "$entry"; }; then
                echo "  {{RED}}✗{{NORMAL}} $entry changed since the audit - never touched"
                ((unfixed += 1))
                continue
            fi
            if [[ -d "$entry" ]]; then
                if rm -rf "$entry"; then
                    echo "  {{GREEN}}✓{{NORMAL}} removed directory $entry"
                    ((fixed += 1))
                else
                    echo "  {{RED}}✗{{NORMAL}} could not remove directory $entry"
                    ((unfixed += 1))
                fi
            else
                if rm -f "$entry"; then
                    echo "  {{GREEN}}✓{{NORMAL}} removed $entry"
                    ((fixed += 1))
                else
                    echo "  {{RED}}✗{{NORMAL}} could not remove $entry"
                    ((unfixed += 1))
                fi
            fi
        done <<<"$leftover_files"
    fi

    if [[ -n "$leftover_imports" ]]; then
        # Same anchored, quoted patterns _remove_template_files uses:
        # only quoted imports of the template's own
        # .just/testing.just / .just/clean-template.just are deleted
        sed -i.tmp -E -e "/^[[:space:]]*import\??[[:space:]]+['\"]\.just\/testing\.just['\"]/d" -e "/^[[:space:]]*import\??[[:space:]]+['\"]\.just\/clean-template\.just['\"]/d" justfile
        rm -f justfile.tmp
        echo "  {{GREEN}}✓{{NORMAL}} stripped stale template imports from justfile"
        ((fixed += 1))
    fi

    if [[ "$vendored_ok" == false ]]; then
        if [[ -f .gitattributes ]]; then
            printf '\n# .just/ modules are vendored template tooling - keep them out of\n# GitHub language statistics (added by reclean)\n.just/** linguist-vendored\n' >> .gitattributes
        else
            printf '# .gitattributes\n\n# .just/ modules are vendored template tooling - keep them out of\n# GitHub language statistics (added by reclean)\n.just/** linguist-vendored\n' > .gitattributes
        fi
        echo "  {{GREEN}}✓{{NORMAL}} marked .just/** linguist-vendored in .gitattributes"
        ((fixed += 1))
    fi

    if [[ "$support_stale" == true ]]; then
        if GITHUB_ORG_REPO=$(origin_org_repo); then
            read -r GITHUB_ORG GITHUB_REPO <<<"$GITHUB_ORG_REPO"
            repoint_support_md .github/SUPPORT.md "$GITHUB_ORG" "$GITHUB_REPO" > .github/SUPPORT.md.tmp
            # Same anchoring as _clean_support's verify: exactly what
            # the rewrite could have fixed, so a rewrite that could
            # not take is reported as unfixed instead of credited
            if grep -qF "https://github.com/fini-net/template-repo/issues" .github/SUPPORT.md.tmp; then
                rm -f .github/SUPPORT.md.tmp
                echo "  {{RED}}✗{{NORMAL}} could not repoint .github/SUPPORT.md"
                echo "  {{YELLOW}}(a search-and-replace of the template's org/repo names would break{{NORMAL}}"
                echo "  {{YELLOW}} the URL this fix looks for - fix the links by hand){{NORMAL}}"
                ((unfixed += 1))
            else
                mv .github/SUPPORT.md.tmp .github/SUPPORT.md
                echo "  {{GREEN}}✓{{NORMAL}} repointed .github/SUPPORT.md at this repo"
                ((fixed += 1))
            fi
        else
            echo "  {{RED}}✗{{NORMAL}} cannot determine org/repo from the git origin remote - .github/SUPPORT.md left as-is"
            ((unfixed += 1))
        fi
    fi

    if [[ "$unfixed" -gt 0 || -n "$declined" ]]; then
        declined_count=0
        if [[ -n "$declined" ]]; then
            # grep -c prints 0 and exits 1 when nothing matches; || true
            # keeps an empty-lines-only edge from tripping set -e here
            declined_count=$(printf '%s\n' "$declined" | grep -c . || true)
        fi
        echo
        echo "{{YELLOW}}Not everything could be fixed - $unfixed fix(es) failed, $declined_count entry/entries declined (charter or directory allowlist) and left untouched - see above{{NORMAL}}"
        if [[ "$declined_count" -gt 0 ]]; then
            echo "{{YELLOW}}Declined entries are never touched, so this audit keeps exiting 1 until they are{{NORMAL}}"
            echo "{{YELLOW}}gone - remove them by hand, or report the manifest entries to the template repo{{NORMAL}}"
        fi
        exit 1
    fi

    echo
    echo "{{GREEN}}All fixed - this repo now matches the clean_template end state{{NORMAL}}"
    exit 0

# test template sync logic
[group('Testing/Automation')]
template_sync_test:
    #!/usr/bin/env bash
    set -euo pipefail

    # Test harness and fixtures are removed by clean_template from derived
    # repos, so this recipe only works in template-repo itself (#346)
    if ! grep -q "fini-net/template-repo" .repo.toml 2>/dev/null; then
        echo "{{YELLOW}}template_sync_test is only available in template-repo{{NORMAL}}"
        echo "The test harness (.just/lib/template_sync_test.sh and fixtures) is"
        echo "removed by clean_template in derived repos."
        exit 0
    fi

    echo "{{BLUE}}Testing template sync logic...{{NORMAL}}"

    if .just/lib/template_sync_test.sh; then
        echo "{{GREEN}}All template sync tests passed!{{NORMAL}}"
    else
        echo "{{RED}}Some template sync tests failed{{NORMAL}}"
        exit 1
    fi
