"use client";

import { CopilotKit } from "@copilotkit/react-core";
import { CopilotChat } from "@copilotkit/react-ui";
import { Sidebar } from "@/components/ui/sidebar";
import { ChatHistory } from "./chat-history";
import { useThreadManagement } from "@/app/hooks/useThreadManagement";

export function Workspace() {
  const { threadId, createNewThread, loadThread } = useThreadManagement();

  return (
    <div className="flex h-screen w-full">
      {/* Left sidebar: thread history */}
      <Sidebar width="w-72">
        <div className="p-4 border-b">
          <h2 className="text-lg font-semibold text-gray-800">Chat History</h2>
        </div>
        <ChatHistory
          onNewChat={createNewThread}
          onLoadThread={loadThread}
          activeThreadId={threadId}
        />
      </Sidebar>

      {/* Main chat area - remounts when threadId changes via key prop */}
      {threadId ? (
        <CopilotKit
          key={threadId}
          runtimeUrl="http://localhost:8000/copilotkit"
          agent="chat_agent"
          threadId={threadId}
        >
          <div className="flex-1 flex flex-col overflow-hidden">
            <div className="p-4 border-b bg-white">
              <h1 className="text-lg font-semibold">Chat</h1>
              <p className="text-xs text-gray-500">Thread: {threadId}</p>
            </div>
            <CopilotChat
              className="flex-1 overflow-hidden"
              labels={{
                title: "Chat Agent",
                initial:
                  "Hello! I can echo messages, tell you the current time, or add numbers. Try: 'add 42 and 58' or 'what time is it?'",
                placeholder: "Send a message...",
              }}
            />
          </div>
        </CopilotKit>
      ) : (
        <div className="flex-1 flex items-center justify-center text-gray-500">
          Loading...
        </div>
      )}
    </div>
  );
}
