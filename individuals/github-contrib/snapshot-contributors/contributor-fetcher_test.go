package main

import (
	"encoding/csv"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

// contributorsJSON mimics the /repos/{owner}/{repo}/stats/contributors
// payload. The three contributors are picked so commits, additions and
// deletions each rank them in a different order.
const contributorsJSON = `[
	{"author": {"login": "alice", "id": 1, "avatar_url": "https://a", "type": "User"},
		"total": 10,
		"weeks": [{"w": 1, "a": 5, "d": 50, "c": 6}, {"w": 2, "a": 5, "d": 50, "c": 4}]},
	{"author": {"login": "bob", "id": 2, "avatar_url": "https://b", "type": "User", "site_admin": true},
		"total": 5,
		"weeks": [{"w": 1, "a": 1000, "d": 1, "c": 5}, {"w": 2, "a": 0, "d": 0, "c": 0}]},
	{"author": {"login": "bot[bot]", "id": 3, "avatar_url": "https://c", "type": "Bot"},
		"total": 1,
		"weeks": [{"w": 1, "a": 100, "d": 500, "c": 1}, {"w": 2, "a": 1, "d": 1, "c": 0}]}
]`

func loadFixture(t *testing.T) []ContributorStats {
	t.Helper()
	var cs []ContributorStats
	if err := json.Unmarshal([]byte(contributorsJSON), &cs); err != nil {
		t.Fatalf("fixture: %v", err)
	}
	return cs
}

func TestEnrichContributors(t *testing.T) {
	got := enrichContributors(loadFixture(t))

	want := []EnrichedContributor{
		{Login: "alice", UserID: 1, AvatarURL: "https://a", Type: "User",
			TotalCommits: 10, TotalAdditions: 10, TotalDeletions: 100, WeeksActive: 2,
			RankByCommits: 1, RankByAdditions: 3, RankByDeletions: 2},
		{Login: "bob", UserID: 2, AvatarURL: "https://b", Type: "User", SiteAdmin: true,
			TotalCommits: 5, TotalAdditions: 1000, TotalDeletions: 1, WeeksActive: 1,
			RankByCommits: 2, RankByAdditions: 1, RankByDeletions: 3},
		// A week with additions but no commits does not count as active.
		{Login: "bot[bot]", UserID: 3, AvatarURL: "https://c", Type: "Bot",
			TotalCommits: 1, TotalAdditions: 101, TotalDeletions: 501, WeeksActive: 1,
			RankByCommits: 3, RankByAdditions: 2, RankByDeletions: 1},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("enrichContributors =\n%+v\nwant\n%+v", got, want)
	}
}

func TestEnrichContributorsSortsByCommits(t *testing.T) {
	cs := loadFixture(t)
	// Reverse the input; output order must still be by commits descending.
	cs[0], cs[2] = cs[2], cs[0]
	got := enrichContributors(cs)
	for i, login := range []string{"alice", "bob", "bot[bot]"} {
		if got[i].Login != login {
			t.Errorf("position %d = %s, want %s", i, got[i].Login, login)
		}
	}
}

func TestEnrichContributorsEmpty(t *testing.T) {
	got := enrichContributors(nil)
	if got == nil || len(got) != 0 {
		t.Errorf("enrichContributors(nil) = %#v, want empty non-nil slice", got)
	}
}

func TestCalculateRankingsPreservesOrder(t *testing.T) {
	cs := []EnrichedContributor{
		{Login: "x", TotalCommits: 1, TotalAdditions: 30, TotalDeletions: 2},
		{Login: "y", TotalCommits: 3, TotalAdditions: 10, TotalDeletions: 1},
		{Login: "z", TotalCommits: 2, TotalAdditions: 20, TotalDeletions: 3},
	}
	calculateRankings(cs)

	type ranks struct{ c, a, d int }
	want := map[string]ranks{"x": {3, 1, 2}, "y": {1, 3, 3}, "z": {2, 2, 1}}
	for i, login := range []string{"x", "y", "z"} {
		if cs[i].Login != login {
			t.Fatalf("calculateRankings reordered input: %v", cs)
		}
		got := ranks{cs[i].RankByCommits, cs[i].RankByAdditions, cs[i].RankByDeletions}
		if got != want[login] {
			t.Errorf("%s ranks = %+v, want %+v", login, got, want[login])
		}
	}
}

func TestWriteCSV(t *testing.T) {
	path := filepath.Join(t.TempDir(), "out.csv")
	if err := writeCSV(path, enrichContributors(loadFixture(t))); err != nil {
		t.Fatalf("writeCSV: %v", err)
	}

	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		t.Fatalf("reading CSV back: %v", err)
	}

	if len(rows) != 4 {
		t.Fatalf("got %d rows, want header + 3", len(rows))
	}
	wantHeader := []string{
		"login", "user_id", "avatar_url", "type", "site_admin",
		"total_commits", "total_additions", "total_deletions", "weeks_active",
		"rank_by_commits", "rank_by_additions", "rank_by_deletions",
	}
	if !reflect.DeepEqual(rows[0], wantHeader) {
		t.Errorf("header = %v", rows[0])
	}
	wantBob := []string{"bob", "2", "https://b", "User", "true", "5", "1000", "1", "1", "2", "1", "3"}
	if !reflect.DeepEqual(rows[2], wantBob) {
		t.Errorf("bob row = %v, want %v", rows[2], wantBob)
	}
}

func TestWriteCSVBadPath(t *testing.T) {
	if err := writeCSV(filepath.Join(t.TempDir(), "missing", "out.csv"), nil); err == nil {
		t.Error("writeCSV into missing dir succeeded, want error")
	}
}
