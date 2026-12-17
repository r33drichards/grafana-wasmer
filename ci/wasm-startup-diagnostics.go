//go:build wasip1 && grafana_wasm_diagnostics

package main

import (
	"fmt"
	"os"
	"runtime"
	"time"
)

// WASI cannot rely on a host SIGQUIT to produce Go goroutine stacks.
// This CI-only watchdog is opt-in, bounded, and does not change server behavior.
func init() {
	if os.Getenv("GRAFANA_WASM_DIAGNOSTICS") != "1" {
		return
	}
	fmt.Fprintln(os.Stderr, "WASM_STARTUP_DIAGNOSTICS enabled")
	go func() {
		started := time.Now()
		for sample, delay := range []time.Duration{30 * time.Second, 90 * time.Second, 180 * time.Second} {
			time.Sleep(delay)
			var memory runtime.MemStats
			runtime.ReadMemStats(&memory)
			buffer := make([]byte, 512<<10)
			n := runtime.Stack(buffer, true)
			header := fmt.Sprintf("WASM_STARTUP_SAMPLE sample=%d elapsed=%s heap_alloc=%d heap_sys=%d sys=%d num_gc=%d goroutines=%d stack_bytes=%d stack_capacity=%d\n\n",
				sample, time.Since(started), memory.HeapAlloc, memory.HeapSys, memory.Sys, memory.NumGC, runtime.NumGoroutine(), n, len(buffer))
			path := fmt.Sprintf("/tmp/grafana-startup-%d.txt", sample)
			if err := os.WriteFile(path, append([]byte(header), buffer[:n]...), 0600); err != nil {
				fmt.Fprintf(os.Stderr, "WASM_STARTUP_DIAGNOSTICS write failed: %v\n", err)
				return
			}
			fmt.Fprint(os.Stderr, header)
		}
	}()
}
