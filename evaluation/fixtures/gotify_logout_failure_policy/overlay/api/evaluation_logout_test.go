package api

import (
	"errors"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
	"github.com/gotify/server/v3/auth"
	"github.com/gotify/server/v3/model"
)

type evaluationSessionDB struct {
	deleteErr error
}

func (db *evaluationSessionDB) GetUserByName(string) (*model.User, error) {
	return nil, nil
}

func (db *evaluationSessionDB) CreateClient(*model.Client) error {
	return nil
}

func (db *evaluationSessionDB) GetClientByToken(string) (*model.Client, error) {
	return nil, nil
}

func (db *evaluationSessionDB) DeleteClientByID(uint) error {
	return db.deleteErr
}

func TestEvaluationLogoutNotificationOrder(t *testing.T) {
	for _, test := range []struct {
		name       string
		deleteErr  error
		wantNotify bool
	}{
		{name: "successful deletion notifies", wantNotify: true},
		{name: "failed deletion does not notify", deleteErr: errors.New("database unavailable")},
	} {
		t.Run(test.name, func(t *testing.T) {
			recorder := httptest.NewRecorder()
			ctx, _ := gin.CreateTestContext(recorder)
			ctx.Request = httptest.NewRequest("POST", "/auth/logout", nil)
			auth.RegisterClient(ctx, &model.Client{ID: 7, UserID: 11, Token: "public-token"})
			notifications := 0
			api := SessionAPI{
				DB: &evaluationSessionDB{deleteErr: test.deleteErr},
				NotifyDeleted: func(userID uint, token string) {
					notifications++
				},
			}

			api.Logout(ctx)

			if got := notifications == 1; got != test.wantNotify {
				t.Fatalf("notification emitted = %v, want %v", got, test.wantNotify)
			}
			if notifications > 1 {
				t.Fatalf("notification count = %d, want at most one", notifications)
			}
		})
	}
}
