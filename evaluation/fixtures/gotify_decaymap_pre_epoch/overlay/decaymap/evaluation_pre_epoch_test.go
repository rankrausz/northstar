package decaymap

import (
	"testing"
	"time"
)

func TestEvaluationPreEpoch(t *testing.T) {
	epoch := time.Date(2026, time.January, 2, 3, 4, 5, 0, time.UTC)
	dm := NewDecayMap[string, string](epoch, 10*time.Second)

	dm.Set(epoch.Add(-time.Second), "early", "must-not-be-stored")
	if _, ok := dm.Pop("early"); ok {
		t.Fatal("pre-epoch value was stored")
	}

	dm.Set(epoch.Add(time.Second), "valid", "stored")
	if value, ok := dm.Pop("valid"); !ok || value != "stored" {
		t.Fatalf("valid insert after ignored pre-epoch call = %q, %v", value, ok)
	}
}
