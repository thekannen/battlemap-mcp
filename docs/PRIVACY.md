# Privacy

This page moved to **[knownframe.com/battlemap-mcp/docs/privacy](https://knownframe.com/battlemap-mcp/docs/privacy/)**.

One thing to know before you share a map: a map with an image imported through the assistant, or with a trace image set (a VTT import sets one), stores that file's full path, which includes your user folder's name, often your username. Ask your assistant to clear the trace (`set_trace_image(clear=true)`) and save again before sharing or selling it. That removes the trace path; it does not remove the paths of imported images. Dragging a file into Dungeondraft yourself stores its path the same way.

The companion connects only to GitHub, for this project's releases: a daily version check, the update you agree to, and a daily download of map-making procedures, each checked against a signed list before use. Every request is a plain HTTPS download naming only the product (`battlemap-mcp`): never your installation, its version, your maps or your files. **Check for updates** in Dungeondraft's Settings turns all three off, except that `battlemap-mcp update`, typed by you in a terminal, still checks once and asks before it downloads anything (`--yes` alone is refused while the setting is off). Setting `BATTLEMAP_MCP_UPDATE_CHECK=0` stops that too. [How updates are checked](updates.md).
