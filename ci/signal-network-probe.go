// A separate-process TCP regression probe, not a substitute Grafana backend.
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/signal"
	"runtime"
	"sync"
	"syscall"
	"time"
)

func exchange(conn net.Conn, payload string) error {
	if err := conn.SetDeadline(time.Now().Add(2 * time.Second)); err != nil {
		return err
	}
	if _, err := io.WriteString(conn, payload); err != nil {
		return err
	}
	buf := make([]byte, len(payload))
	if _, err := io.ReadFull(conn, buf); err != nil {
		return err
	}
	if string(buf) != payload {
		return fmt.Errorf("response mismatch")
	}
	return nil
}

func check(mode, addr string) (int, error) {
	if runtime.GOOS != "wasip1" || runtime.GOARCH != "wasm" {
		return 0, fmt.Errorf("probe must run as actual wasip1/wasm")
	}
	if mode == "unguarded-signals" {
		// Connect first so this isolates an established socket's delayed read.
		conn, err := net.DialTimeout("tcp", addr, 2*time.Second)
		if err != nil {
			return 0, err
		}
		defer conn.Close()
		ch := make(chan os.Signal, 1)
		signal.Notify(ch, os.Interrupt, syscall.SIGTERM)
		if err := exchange(conn, "signal-starvation\n"); err != nil {
			return 0, err
		}
		return 1, nil
	}
	if mode != "wasi-no-signals" {
		return 0, fmt.Errorf("unknown probe mode")
	}
	// Four connections, six delayed round trips each, from separate goroutines.
	// Deadlines and byte equality remain mandatory in the successful case.
	var wg sync.WaitGroup
	errors := make(chan error, 4)
	for worker := 0; worker < 4; worker++ {
		wg.Add(1)
		go func(worker int) {
			defer wg.Done()
			conn, err := net.DialTimeout("tcp", addr, 2*time.Second)
			if err != nil {
				errors <- err
				return
			}
			defer conn.Close()
			for request := 0; request < 6; request++ {
				if err := exchange(conn, fmt.Sprintf("worker-%d-request-%d\n", worker, request)); err != nil {
					errors <- err
					return
				}
			}
		}(worker)
	}
	wg.Wait()
	close(errors)
	for err := range errors {
		return 0, err
	}
	return 24, nil
}

func main() {
	if len(os.Args) != 3 {
		panic("usage: probe MODE ADDRESS")
	}
	started := time.Now()
	completed, err := check(os.Args[1], os.Args[2])
	result := map[string]any{"mode": os.Args[1], "completed": completed,
		"elapsed_seconds": time.Since(started).Seconds(), "passed": err == nil}
	if err != nil {
		result["error"] = err.Error()
		if nerr, ok := err.(net.Error); ok {
			result["timeout"] = nerr.Timeout()
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
		panic(err)
	}
	if err != nil {
		os.Exit(2)
	}
}
