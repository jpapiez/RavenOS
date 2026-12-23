# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Sourced by ravenos-ab.sh. When the safety copy is refreshed (design-ab-upgrades.md §9, Q290: at least 3 hours after
# the last change, only while idle). Kept apart, without any drive access, so the tests can run it on any PC.
#
#   ravenos_ab_due <spare> <fp> <copy_fp> <seen_at> <now> <wait_s>
#     spare    state of the spare side: none|incomplete|copy|ready|previous|failed
#     fp       what the running system holds now; copy_fp = what it held when the copy was made
#     seen_at  when fp was first seen (epoch s); now; wait_s = the wait after a change (3 h)
#   prints one word:
#     now      no copy at all yet (fresh setup): copy as soon as the printer is idle
#     due      the wait is over: copy when the printer is idle and Klipper is fine
#     wait     a change is waiting out its 3 hours (also after a switch: the side that was left may still be wanted)
#     current  the copy already holds what runs
#     never    the spare side holds an upgrade waiting for its trial start: it must not be overwritten

RAVENOS_AB_WAIT=$((3 * 3600))

ravenos_ab_due() {
	local spare=$1 fp=$2 copy_fp=$3 seen_at=$4 now=$5 wait=$6
	case "$spare" in
		ready) echo never; return ;;
		none | '') echo now; return ;;
	esac
	# only a finished copy can be up to date; after a switch the spare side is the one that was left (previous)
	if [ "$spare" = copy ] && [ -n "$copy_fp" ] && [ "$fp" = "$copy_fp" ]; then
		echo current
		return
	fi
	[[ "$seen_at" =~ ^[0-9]+$ ]] || seen_at=$now
	if [ $((now - seen_at)) -ge "$wait" ]; then echo due; else echo wait; fi
}

# Q381 = 1 (design-ab-upgrades.md §10a): the RavenOS folder lives on the data partition that both sides share, so the
# safety copy doesn't hold it. Go back moves it to the version the copy was made with; a failed trial moves it back.
#
#   ravenos_folder_rev <dir>          the folder's version (git commit), empty when it isn't a git copy
#   ravenos_folder_move <dir> <rev>   move the folder to <rev>. Files the user changed (edited, deleted or added) that
#                                     differ between the two versions stay exactly as the user left them; their names
#                                     are printed, one per line. Exit 1 = not moved, the reason on stderr.
#   ravenos_owner_run <this file> <dir> <function> [args…]
#                                     run one of these functions as the folder's owner (git refuses root in a user's
#                                     folder, and files written back must stay the user's)
ravenos_folder_rev() { git -C "$1" rev-parse -q --verify HEAD 2> /dev/null || true; }

ravenos_folder_move() {
	local dir=$1 to=$2 from want t f
	from=$(ravenos_folder_rev "$dir")
	[ -n "$from" ] || { echo "the RavenOS folder isn't a git copy" >&2; return 1; }
	want=$(git -C "$dir" rev-parse -q --verify "$to^{commit}" 2> /dev/null) || { echo "RavenOS version ${to:0:7} isn't in the folder any more" >&2; return 1; }
	[ "$from" != "$want" ] || return 0
	[ ! -e "$dir/.git/index.lock" ] || { echo "an update is being written in the RavenOS folder" >&2; return 1; }
	local -a mine=()
	while IFS= read -r f; do [ -z "$f" ] || mine+=("$f"); done < <(
		comm -12 <({ git -C "$dir" diff --name-only HEAD; git -C "$dir" ls-files --others --exclude-standard; } | LC_ALL=C sort -u) \
			<(git -C "$dir" diff --name-only HEAD "$want" | LC_ALL=C sort -u))
	t=$(mktemp -d) || return 1
	: > "$t/gone"
	# the user's versions aside, those files back to the folder's own version, so git can move cleanly
	for f in "${mine[@]}"; do
		if [ -e "$dir/$f" ] || [ -L "$dir/$f" ]; then
			mkdir -p "$t/f/$(dirname "$f")" && cp -a "$dir/$f" "$t/f/$f" || { rm -rf "$t"; echo "couldn't keep $f aside" >&2; return 1; }
		else
			printf '%s\n' "$f" >> "$t/gone"
		fi
		if git -C "$dir" cat-file -e "HEAD:$f" 2> /dev/null; then git -C "$dir" checkout -q HEAD -- "$f"; else rm -f "$dir/$f"; fi
	done
	local rc=0
	git -C "$dir" reset -q --keep "$want" 2> "$t/err" || rc=1
	# the user's versions back, also when git refused (then the folder is as it was)
	for f in "${mine[@]}"; do
		if grep -qxF -- "$f" "$t/gone"; then
			rm -f "$dir/$f"
		else
			mkdir -p "$dir/$(dirname "$f")" && rm -rf "${dir:?}/$f" && cp -a "$t/f/$f" "$dir/$f"
		fi
	done
	if [ "$rc" != 0 ]; then
		echo "git couldn't move the RavenOS folder: $(tail -1 "$t/err")" >&2
		rm -rf "$t"
		return 1
	fi
	rm -rf "$t"
	[ "${#mine[@]}" = 0 ] || printf '%s\n' "${mine[@]}"
}

ravenos_owner_run() {
	local pol=$1 dir=$2 u h
	shift 2
	u=$(stat -c %u "$dir" 2> /dev/null) || return 1
	if [ "$u" = "$(id -u)" ]; then
		"$@"
		return
	fi
	h=$(getent passwd "$u" | cut -d: -f6)
	# setpriv, not runuser: no PAM session lines in the journal
	HOME=$h setpriv --reuid="$u" --regid="$(id -g "$u")" --init-groups bash -c '. "$1"; shift; "$@"' _ "$pol" "$@"
}
