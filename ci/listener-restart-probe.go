// A real Wasm TCP listener, driven by a separate native client in CI.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"runtime"
	"syscall"
	"time"
)

func check(mode, address, token string) error {
	if runtime.GOOS != "wasip1" || runtime.GOARCH != "wasm" {
		return fmt.Errorf("probe must run as actual wasip1/wasm")
	}
	if mode != "serve" && mode != "bind-only" {
		return fmt.Errorf("invalid mode")
	}
	listener, err := net.Listen("tcp4", address)
	if err != nil {
		return err
	}
	defer listener.Close()
	if mode == "bind-only" {
		return nil
	}
	if err := listener.(*net.TCPListener).SetDeadline(time.Now().Add(30 * time.Second)); err != nil {
		return err
	}
	if err := json.NewEncoder(os.Stdout).Encode(map[string]any{"ready": true, "address": listener.Addr().String()}); err != nil {
		return err
	}
	conn, err := listener.Accept()
	if err != nil {
		return err
	}
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		return err
	}
	payload := token + "\n"
	buf := make([]byte, len(payload))
	if _, err := io.ReadFull(conn, buf); err != nil {
		return err
	}
	if string(buf) != payload {
		return fmt.Errorf("request mismatch")
	}
	if _, err := io.WriteString(conn, payload); err != nil {
		return err
	}
	// Active close: the native client waits for EOF before closing its side.
	// This leaves the server's port in TIME_WAIT after the Wasm process exits.
	return conn.Close()
}

func main() {
	if len(os.Args) != 4 {
		panic("usage: probe MODE ADDRESS TOKEN")
	}
	err := check(os.Args[1], os.Args[2], os.Args[3])
	result := map[string]any{"mode": os.Args[1], "passed": err == nil}
	if err != nil {
		result["error"] = err.Error()
		result["address_in_use"] = errors.Is(err, syscall.EADDRINUSE)
	}
	if encodeErr := json.NewEncoder(os.Stdout).Encode(result); encodeErr != nil {
		panic(encodeErr)
	}
	if err != nil {
		os.Exit(2)
	}
}
