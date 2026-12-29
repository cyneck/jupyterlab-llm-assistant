// The server owns file operations, authorization, snapshots and the actor identity.
import { Type } from "typebox";
import { createConnection } from "node:net";

function invoke(name, args, signal) {
  return new Promise((resolve, reject) => {
    const socket = createConnection({host: "127.0.0.1", port: Number(process.env.JLAB_PI_PORT)});
    const abort = () => socket.destroy(new Error("操作已取消"));
    let buffer = "";
    signal?.addEventListener("abort", abort, {once:true});
    socket.setEncoding("utf8");
    socket.on("error", reject);
    socket.on("close", () => {
      signal?.removeEventListener("abort", abort);
      reject(new Error("安全服务已断开"));
    });
    socket.on("connect", () => {
      if (signal?.aborted) return abort();
      socket.write(JSON.stringify({token:process.env.JLAB_PI_TOKEN, name, args}) + "\n");
    });
    socket.on("data", chunk => {
      buffer += chunk;
      if (!buffer.includes("\n")) return;
      socket.destroy();
      try {
        const answer = JSON.parse(buffer);
        if (answer.error) reject(new Error(answer.error));
        else resolve({content:[{type:"text", text:answer.result || "OK"}], details:{}});
      } catch (e) { reject(e); }
    });
  });
}

export default function (pi) {
  const path = Type.String({description:"Workspace relative path"});
  const folder = Type.Optional(path);
  const allowed = new Set();
  function register(name, description, schema) {
    const tool = "workspace_" + name;
    allowed.add(tool);
    pi.registerTool({name:tool, label:description, description, parameters:Type.Object(schema),
      execute: (_id, args, signal) => invoke(name,args,signal)});
  }
  register("list", "List files in a workspace directory", {path:folder});
  register("search", "Find literal text in workspace files", {path:folder,query:Type.String()});
  register("read", "Read text starting at line offset (1-based)", {path,offset:Type.Optional(Type.Integer())});
  register("edit", "Replace one unique exact substring", {path,old:Type.String(),new:Type.String()});
  register("write", "Create or replace a text file", {path,content:Type.String()});
  register("trash", "Recycle a single file after user approval", {path});
  register("command", "Request git status, git branch or pwd only", {command:Type.String()});
  pi.on("tool_call", event => {
    if (!allowed.has(event.toolName)) return {block:true,reason:"Only protected workspace tools are enabled"};
  });
}
