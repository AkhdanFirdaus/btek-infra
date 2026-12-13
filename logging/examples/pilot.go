package main

import (
	"log/slog"
	"os"
	"time"
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	logger.Info("btek-pilot-go")
	for {
		time.Sleep(time.Minute)
	}
}
