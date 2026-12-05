package main

// Deterministic unit tests for jackpot-checker. The fuzz targets in
// fuzz_test.go prove robustness against garbage; these pin down the
// expected results for known-good and known-bad inputs.

import (
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestCustomTimeUnmarshalJSON(t *testing.T) {
	tests := []struct {
		name    string
		input   string
		want    time.Time
		wantErr bool
	}{
		{"api format", `"2025-12-03T08:00:00"`, time.Date(2025, 12, 3, 8, 0, 0, 0, time.UTC), false},
		{"end of day", `"2026-02-14T23:59:59"`, time.Date(2026, 2, 14, 23, 59, 59, 0, time.UTC), false},
		{"null", `null`, time.Time{}, true},
		{"empty", ``, time.Time{}, true},
		{"lone quote", `"`, time.Time{}, true},
		{"unquoted", `2025-12-03T08:00:00`, time.Time{}, true},
		{"date only", `"2025-12-03"`, time.Time{}, true},
		{"with zone", `"2025-12-03T08:00:00Z"`, time.Time{}, true},
		{"bad month", `"2025-13-03T08:00:00"`, time.Time{}, true},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			var ct CustomTime
			err := ct.UnmarshalJSON([]byte(tt.input))
			if tt.wantErr {
				if err == nil {
					t.Fatalf("UnmarshalJSON(%q) = nil error, want error", tt.input)
				}
				return
			}
			if err != nil {
				t.Fatalf("UnmarshalJSON(%q) error: %v", tt.input, err)
			}
			if !ct.Equal(tt.want) {
				t.Errorf("UnmarshalJSON(%q) = %v, want %v", tt.input, ct.Time, tt.want)
			}
			if ct.Location() != time.UTC {
				t.Errorf("UnmarshalJSON(%q) location = %v, want UTC", tt.input, ct.Location())
			}
		})
	}
}

func TestBuildJackpotRecord(t *testing.T) {
	drawDate := time.Date(2025, 12, 3, 8, 0, 0, 0, time.UTC)
	mk := func(jackpot, cash float64) *LotteryResponse {
		return &LotteryResponse{NextDraw: Draw{
			DrawNumber:    1234,
			DrawDate:      CustomTime{drawDate},
			Jackpot:       jackpot,
			EstimatedCash: cash,
		}}
	}

	t.Run("rounds to whole dollars", func(t *testing.T) {
		before := time.Now().UTC()
		rec, err := buildJackpotRecord("Powerball", mk(100_000_000.6, 45_000_000.4))
		if err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if rec.Game != "Powerball" || rec.DrawNumber != 1234 || !rec.DrawDate.Equal(drawDate) {
			t.Errorf("identity fields wrong: %+v", rec)
		}
		if rec.Jackpot != 100_000_001 {
			t.Errorf("Jackpot = %d, want 100000001", rec.Jackpot)
		}
		if rec.EstimatedCash != 45_000_000 {
			t.Errorf("EstimatedCash = %d, want 45000000", rec.EstimatedCash)
		}
		if rec.CheckedAt.Before(before) || rec.CheckedAt.Location() != time.UTC {
			t.Errorf("CheckedAt = %v, want UTC time at or after %v", rec.CheckedAt, before)
		}
	})

	t.Run("boundaries accepted", func(t *testing.T) {
		if _, err := buildJackpotRecord("x", mk(0, maxJackpotAmount)); err != nil {
			t.Errorf("unexpected error at bounds: %v", err)
		}
	})

	for _, tt := range []struct {
		name          string
		jackpot, cash float64
		wantSubstring string
	}{
		{"negative jackpot", -1, 0, "jackpot amount"},
		{"huge jackpot", maxJackpotAmount + 1, 0, "jackpot amount"},
		{"negative cash", 0, -1, "estimated cash"},
		{"huge cash", 0, 1e308, "estimated cash"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			_, err := buildJackpotRecord("x", mk(tt.jackpot, tt.cash))
			if err == nil || !strings.Contains(err.Error(), tt.wantSubstring) {
				t.Errorf("error = %v, want one mentioning %q", err, tt.wantSubstring)
			}
		})
	}
}

const sampleResponse = `{
	"GameId": 12,
	"GameName": "Powerball",
	"TotalDrawsPlayed": 999,
	"NextDraw": {
		"DrawNumber": 1550,
		"DrawDate": "2025-12-03T08:00:00",
		"JackpotAmount": 250000000,
		"EstimatedCashValue": 115500000.49,
		"DrawCloseTime": "7:45 PM"
	}
}`

func TestFetchJackpotFrom(t *testing.T) {
	tests := []struct {
		name    string
		status  int
		body    string
		wantErr string
	}{
		{"ok", http.StatusOK, sampleResponse, ""},
		{"server error", http.StatusInternalServerError, "oops", "status 500"},
		{"not found", http.StatusNotFound, "", "status 404"},
		{"malformed json", http.StatusOK, `{"NextDraw":`, "failed to parse JSON"},
		{"bad date", http.StatusOK, `{"NextDraw":{"DrawDate":"tomorrow"}}`, "failed to parse JSON"},
		{"out of range", http.StatusOK, `{"NextDraw":{"DrawDate":"2025-12-03T08:00:00","JackpotAmount":-5}}`, "out of range"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			var gotPath string
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				gotPath = r.URL.Path
				w.WriteHeader(tt.status)
				_, _ = w.Write([]byte(tt.body))
			}))
			defer srv.Close()

			rec, err := fetchJackpotFrom(srv.URL+"/api", PowerballGameID, "Powerball")
			if gotPath != "/api/12/1/1" {
				t.Errorf("request path = %q, want /api/12/1/1", gotPath)
			}
			if tt.wantErr != "" {
				if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
					t.Fatalf("error = %v, want one containing %q", err, tt.wantErr)
				}
				return
			}
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if rec.Game != "Powerball" || rec.DrawNumber != 1550 ||
				rec.Jackpot != 250_000_000 || rec.EstimatedCash != 115_500_000 {
				t.Errorf("record = %+v", rec)
			}
			if want := time.Date(2025, 12, 3, 8, 0, 0, 0, time.UTC); !rec.DrawDate.Equal(want) {
				t.Errorf("DrawDate = %v, want %v", rec.DrawDate, want)
			}
		})
	}
}

func TestFetchJackpotFromUnreachable(t *testing.T) {
	srv := httptest.NewServer(http.NotFoundHandler())
	url := srv.URL
	srv.Close() // nothing listening any more

	if _, err := fetchJackpotFrom(url, MegaMillionsGameID, "Mega Millions"); err == nil ||
		!strings.Contains(err.Error(), "HTTP request failed") {
		t.Errorf("error = %v, want HTTP request failure", err)
	}
}

func TestInitDatabaseAndSaveJackpot(t *testing.T) {
	path := filepath.Join(t.TempDir(), "jackpots.db")
	db, err := initDatabaseAt(path)
	if err != nil {
		t.Fatalf("initDatabaseAt: %v", err)
	}
	defer db.Close()

	// Re-initializing an existing database must be harmless.
	db2, err := initDatabaseAt(path)
	if err != nil {
		t.Fatalf("second initDatabaseAt: %v", err)
	}
	db2.Close()

	checked := time.Date(2025, 12, 2, 17, 30, 45, 0, time.UTC)
	rec := &JackpotRecord{
		Game:          "Mega Millions",
		DrawNumber:    777,
		DrawDate:      time.Date(2025, 12, 5, 8, 0, 0, 0, time.UTC),
		Jackpot:       500_000_000,
		EstimatedCash: 225_000_000,
		CheckedAt:     checked,
	}
	if err := saveJackpot(db, rec); err != nil {
		t.Fatalf("saveJackpot: %v", err)
	}

	var (
		game, drawDate, checkedAt string
		drawNumber                int
		jackpot, cash             int64
	)
	row := db.QueryRow(`SELECT game, draw_number, draw_date, jackpot, estimated_cash, checked_at FROM jackpots`)
	if err := row.Scan(&game, &drawNumber, &drawDate, &jackpot, &cash, &checkedAt); err != nil {
		t.Fatalf("scan: %v", err)
	}
	if game != "Mega Millions" || drawNumber != 777 || jackpot != 500_000_000 || cash != 225_000_000 {
		t.Errorf("row = %s %d %d %d", game, drawNumber, jackpot, cash)
	}
	if drawDate != "2025-12-05" {
		t.Errorf("draw_date = %q, want 2025-12-05", drawDate)
	}
	if checkedAt != "2025-12-02T17:30:45Z" {
		t.Errorf("checked_at = %q, want RFC3339", checkedAt)
	}
}

func TestInitDatabaseAtBadPath(t *testing.T) {
	// sql.Open is lazy, so the failure surfaces when the schema is created.
	path := filepath.Join(t.TempDir(), "no-such-dir", "jackpots.db")
	if db, err := initDatabaseAt(path); err == nil {
		db.Close()
		t.Fatal("initDatabaseAt on a missing directory succeeded, want error")
	}
}

func TestSaveJackpotClosedDB(t *testing.T) {
	db, err := initDatabaseAt(filepath.Join(t.TempDir(), "jackpots.db"))
	if err != nil {
		t.Fatalf("initDatabaseAt: %v", err)
	}
	db.Close()
	if err := saveJackpot(db, &JackpotRecord{}); err == nil {
		t.Error("saveJackpot on closed db succeeded, want error")
	}
}
