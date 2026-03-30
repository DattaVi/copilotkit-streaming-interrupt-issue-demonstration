"use client";

import { useEffect, useState, useCallback } from "react";
import { Button } from "@/components/ui/button";

interface Thread {
  thread_id: string;
  title: string;
  checkpoint_count: number;
  last_checkpoint_id: string;
}

interface ChatHistoryProps {
  onNewChat: () => void;
  onLoadThread: (id: string) => void;
  activeThreadId: string | null;
}

export function ChatHistory({ onNewChat, onLoadThread, activeThreadId }: ChatHistoryProps) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchThreads = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const response = await fetch("/api/query_history");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      setThreads(data.threads ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load threads");
    } finally {
      setLoading(false);
    }
  }, []);

  // Fetch once on mount
  useEffect(() => {
    fetchThreads();
  }, [fetchThreads]);

  return (
    <div className="flex flex-col h-full">
      {/* Header: New Chat + Refresh */}
      <div className="p-3 border-b flex flex-col gap-2">
        <Button variant="default" size="md" className="w-full" onClick={onNewChat}>
          + New Chat
        </Button>
        <button
          onClick={fetchThreads}
          disabled={loading}
          className="w-full text-xs text-gray-500 hover:text-gray-700 flex items-center justify-center gap-1 py-1 rounded hover:bg-gray-100 transition-colors disabled:opacity-50"
        >
          <svg
            className={`w-3 h-3 ${loading ? "animate-spin" : ""}`}
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
            />
          </svg>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {/* Thread list */}
      <div className="flex-1 overflow-y-auto p-2">
        {error && (
          <p className="text-xs text-red-500 text-center p-3">{error}</p>
        )}
        {!loading && !error && threads.length === 0 && (
          <p className="text-xs text-gray-400 text-center p-3">
            No conversations yet.
            <br />
            Start a chat, then refresh.
          </p>
        )}
        {threads.map((thread) => (
          <button
            key={thread.thread_id}
            onClick={() => onLoadThread(thread.thread_id)}
            className={`w-full text-left px-3 py-2 rounded-md mb-1 text-sm transition-colors ${
              activeThreadId === thread.thread_id
                ? "bg-blue-100 text-blue-800 font-medium"
                : "hover:bg-gray-200 text-gray-700"
            }`}
          >
            <div className="font-medium truncate">{thread.title}</div>
            <div className="text-xs text-gray-400 mt-0.5">
              {thread.checkpoint_count} checkpoint{thread.checkpoint_count !== 1 ? "s" : ""}
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}
