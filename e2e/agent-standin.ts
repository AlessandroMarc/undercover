// Stands in for the agent's service on port 8003: it notes which claims it is told to resume.
import { createServer } from "node:http";

const resumed: string[] = [];

createServer((request, response) => {
  const resume = /^\/claims\/([^/]+)\/resume$/.exec(request.url ?? "");
  if (request.method === "POST" && resume?.[1]) {
    resumed.push(resume[1]);
    response.writeHead(202).end();
  } else if (request.method === "GET" && request.url === "/resumed") {
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify(resumed));
  } else {
    response.writeHead(404).end();
  }
}).listen(8003, "127.0.0.1");
