package main

import (
	"bufio"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestUnionFind(t *testing.T) {
	uf := NewUnionFind()

	if got := uf.Find(42); got != 42 {
		t.Errorf("Find on unseen id = %d, want 42", got)
	}

	uf.Union(1, 2)
	uf.Union(3, 4)
	if uf.Find(1) != uf.Find(2) {
		t.Error("1 and 2 should share a root")
	}
	if uf.Find(1) == uf.Find(3) {
		t.Error("1 and 3 should not share a root yet")
	}

	// Merge two equal-rank trees, then hang a singleton off the bigger one
	// from both sides to exercise every union-by-rank branch.
	uf.Union(2, 4)
	uf.Union(5, 1)
	uf.Union(3, 6)
	root := uf.Find(1)
	for _, x := range []int{2, 3, 4, 5, 6} {
		if uf.Find(x) != root {
			t.Errorf("Find(%d) = %d, want root %d", x, uf.Find(x), root)
		}
	}

	// Re-union of already-joined members is a no-op.
	uf.Union(4, 5)
	if uf.Find(4) != root {
		t.Error("re-union changed the root")
	}
}

func day(d, hour int) time.Time {
	return time.Date(2024, 1, d, hour, 0, 0, 0, time.UTC)
}

func TestComputeDailyRankingsEmpty(t *testing.T) {
	if got := computeDailyRankings(nil, "o", nil, 10); got != nil {
		t.Errorf("empty input = %v, want nil", got)
	}
}

func TestComputeDailyRankingsIdentityMerge(t *testing.T) {
	commits := []Commit{
		// Same name, two emails.
		{Author: "Alice", Email: "alice@work.example", Date: day(1, 9)},
		{Author: "Alice", Email: "alice@home.example", Date: day(1, 10)},
		// Different name, an email Alice already used (case differs):
		// still Alice, and the newest name wins as her login.
		{Author: "Alice Smith", Email: "ALICE@home.example", Date: day(2, 9)},
		{Author: "Bob", Email: "bob@example", Date: day(2, 10)},
	}

	got := computeDailyRankings(commits, "git@example:repo.git", nil, 0)
	if len(got) != 2 {
		t.Fatalf("got %d days, want 2", len(got))
	}

	day2 := got[1]
	want := []ContributorRank{
		{Login: "Alice Smith", CumulativeCommits: 3, CommitsToday: 1, Rank: 1},
		{Login: "Bob", CumulativeCommits: 1, CommitsToday: 1, Rank: 2},
	}
	if !reflect.DeepEqual(day2.Contributors, want) {
		t.Errorf("day 2 contributors =\n%+v\nwant\n%+v", day2.Contributors, want)
	}
	if day2.Origin != "git@example:repo.git" {
		t.Errorf("origin = %q", day2.Origin)
	}
}

func TestComputeDailyRankingsTotalsAndTies(t *testing.T) {
	// Deliberately out of order: the function must sort days itself.
	commits := []Commit{
		{Author: "carol", Email: "c@x", Date: day(3, 9)},
		{Author: "alice", Email: "a@x", Date: day(1, 9)},
		{Author: "bob", Email: "b@x", Date: day(1, 10)},
		{Author: "alice", Email: "a@x", Date: day(1, 11)},
		{Author: "bob", Email: "b@x", Date: day(3, 10)},
	}
	tags := []Tag{
		{Name: "v1.0", Date: day(1, 12)},
		{Name: "v1.0.1", Date: day(1, 13)},
		{Name: "v2.0", Date: day(2, 0)}, // a day with no commits: dropped
	}

	got := computeDailyRankings(commits, "o", tags, 0)
	if len(got) != 2 {
		t.Fatalf("got %d days, want 2", len(got))
	}
	if got[0].Date != "2024-01-01" || got[1].Date != "2024-01-03" {
		t.Errorf("dates = %s, %s", got[0].Date, got[1].Date)
	}
	if !reflect.DeepEqual(got[0].Tags, []string{"v1.0", "v1.0.1"}) {
		t.Errorf("day 1 tags = %v", got[0].Tags)
	}
	if got[1].Tags == nil || len(got[1].Tags) != 0 {
		t.Errorf("day 3 tags = %#v, want empty non-nil slice", got[1].Tags)
	}

	// Day 3: alice 2 (none today), bob 2 (1 today), carol 1.
	// alice and bob tie on commits, so login order breaks the tie.
	want := []ContributorRank{
		{Login: "alice", CumulativeCommits: 2, CommitsToday: 0, Rank: 1},
		{Login: "bob", CumulativeCommits: 2, CommitsToday: 1, Rank: 2},
		{Login: "carol", CumulativeCommits: 1, CommitsToday: 1, Rank: 3},
	}
	if !reflect.DeepEqual(got[1].Contributors, want) {
		t.Errorf("day 3 =\n%+v\nwant\n%+v", got[1].Contributors, want)
	}
}

func TestComputeDailyRankingsTopN(t *testing.T) {
	var commits []Commit
	add := func(who string, n int) {
		for i := 0; i < n; i++ {
			commits = append(commits, Commit{Author: who, Email: who + "@x", Date: day(1, i)})
		}
	}
	add("a", 5)
	add("b", 3)
	add("c", 3)
	add("d", 3)
	add("e", 1)

	logins := func(topN int) []string {
		res := computeDailyRankings(commits, "o", nil, topN)
		var out []string
		for _, c := range res[0].Contributors {
			out = append(out, c.Login)
		}
		return out
	}

	tests := []struct {
		topN int
		want []string
	}{
		{1, []string{"a"}},
		{2, []string{"a", "b", "c", "d"}}, // cutoff extends through the tie
		{4, []string{"a", "b", "c", "d"}},
		{5, []string{"a", "b", "c", "d", "e"}},
		{0, []string{"a", "b", "c", "d", "e"}},  // 0 means everyone
		{99, []string{"a", "b", "c", "d", "e"}}, // more than exist
	}
	for _, tt := range tests {
		if got := logins(tt.topN); !reflect.DeepEqual(got, tt.want) {
			t.Errorf("topN=%d: got %v, want %v", tt.topN, got, tt.want)
		}
	}
}

func TestWriteJSON(t *testing.T) {
	path := filepath.Join(t.TempDir(), "out.jsonl")
	in := []DailyStats{
		{Date: "2024-01-01", Origin: "o", Tags: []string{"v1"}, Contributors: []ContributorRank{
			{Login: "a&b <c>", CumulativeCommits: 1, CommitsToday: 1, Rank: 1},
		}},
		{Date: "2024-01-02", Origin: "o", Tags: []string{}},
	}
	if err := writeJSON(path, in); err != nil {
		t.Fatalf("writeJSON: %v", err)
	}

	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()

	var got []DailyStats
	var lines []string
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		lines = append(lines, sc.Text())
		var d DailyStats
		if err := json.Unmarshal(sc.Bytes(), &d); err != nil {
			t.Fatalf("line %d is not JSON: %v", len(lines), err)
		}
		got = append(got, d)
	}
	if len(got) != 2 {
		t.Fatalf("got %d lines, want 2", len(got))
	}
	if got[0].Contributors[0].Login != "a&b <c>" || got[1].Date != "2024-01-02" {
		t.Errorf("round trip mismatch: %+v", got)
	}
	// Pins current behavior: json.Marshal HTML-escapes, so the
	// SetEscapeHTML(false) encoder in writeJSON has no effect.
	if strings.Contains(lines[0], "&") || !strings.Contains(lines[0], "\\"+"u0026") {
		t.Errorf("expected HTML-escaped output, got %s", lines[0])
	}
}

func TestWriteJSONBadPath(t *testing.T) {
	if err := writeJSON(filepath.Join(t.TempDir(), "missing", "x.jsonl"), nil); err == nil {
		t.Error("writeJSON into missing dir succeeded, want error")
	}
}

// gitRepo builds a throwaway repository with known history.
func gitRepo(t *testing.T) string {
	t.Helper()
	if _, err := exec.LookPath("git"); err != nil {
		t.Skip("git not installed")
	}
	dir := t.TempDir()
	run := func(env []string, args ...string) {
		t.Helper()
		cmd := exec.Command("git", append([]string{"-C", dir}, args...)...)
		cmd.Env = append(os.Environ(),
			"GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_SYSTEM=/dev/null",
			"GIT_COMMITTER_NAME=Committer", "GIT_COMMITTER_EMAIL=committer@x")
		cmd.Env = append(cmd.Env, env...)
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("git %v: %v\n%s", args, err, out)
		}
	}
	commit := func(name, email, date, msg string) {
		run([]string{
			"GIT_AUTHOR_NAME=" + name, "GIT_AUTHOR_EMAIL=" + email,
			"GIT_AUTHOR_DATE=" + date, "GIT_COMMITTER_DATE=" + date,
		}, "commit", "--allow-empty", "-q", "-m", msg)
	}

	run(nil, "init", "-q", "-b", "main")
	commit("Alice", "alice@x", "2024-01-01T10:00:00Z", "first")
	commit("Bob", "bob@x", "2024-01-02T10:00:00Z", "second")
	run(nil, "tag", "light")
	run([]string{"GIT_COMMITTER_DATE=2024-01-03T12:00:00Z"}, "tag", "-a", "annotated", "-m", "release")
	run(nil, "checkout", "-q", "-b", "side")
	commit("Carol", "carol@x", "2024-01-04T10:00:00Z", "side work")
	run(nil, "checkout", "-q", "main")
	run(nil, "remote", "add", "origin", "https://example.invalid/repo.git")
	return dir
}

func TestGitHelpers(t *testing.T) {
	dir := gitRepo(t)

	t.Run("fetchCommits branch", func(t *testing.T) {
		got, err := fetchCommits(dir, "main")
		if err != nil {
			t.Fatal(err)
		}
		if len(got) != 2 {
			t.Fatalf("got %d commits on main, want 2", len(got))
		}
		if got[0].Author != "Alice" || got[0].Email != "alice@x" || got[0].Subject != "first" {
			t.Errorf("first commit = %+v", got[0])
		}
		if !got[0].Date.Before(got[1].Date) {
			t.Error("commits not sorted oldest first")
		}
		if len(got[0].Hash) < 40 {
			t.Errorf("hash = %q", got[0].Hash)
		}
	})

	t.Run("fetchCommits all", func(t *testing.T) {
		got, err := fetchCommits(dir, "")
		if err != nil {
			t.Fatal(err)
		}
		if len(got) != 3 || got[2].Author != "Carol" {
			t.Errorf("got %+v, want 3 commits ending with Carol", got)
		}
	})

	t.Run("fetchTags", func(t *testing.T) {
		got, err := fetchTags(dir)
		if err != nil {
			t.Fatal(err)
		}
		names := map[string]time.Time{}
		for _, tg := range got {
			names[tg.Name] = tg.Date
		}
		if len(names) != 2 {
			t.Fatalf("tags = %+v, want light and annotated", got)
		}
		if d := names["light"]; !d.Equal(time.Date(2024, 1, 2, 10, 0, 0, 0, time.UTC)) {
			t.Errorf("light tag date = %v, want commit date", d)
		}
		if _, ok := names["annotated"]; !ok {
			t.Error("annotated tag missing")
		}
	})

	t.Run("getOriginURL", func(t *testing.T) {
		got, err := getOriginURL(dir)
		if err != nil || got != "https://example.invalid/repo.git" {
			t.Errorf("getOriginURL = %q, %v", got, err)
		}
	})

	t.Run("not a repo", func(t *testing.T) {
		nope := t.TempDir()
		if _, err := fetchCommits(nope, ""); err == nil {
			t.Error("fetchCommits outside a repo succeeded")
		}
		if _, err := fetchTags(nope); err == nil {
			t.Error("fetchTags outside a repo succeeded")
		}
		if _, err := getOriginURL(nope); err == nil {
			t.Error("getOriginURL outside a repo succeeded")
		}
	})
}
