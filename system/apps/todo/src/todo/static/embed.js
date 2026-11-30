// Starts the embedded whiteboard (GET /embed/whiteboard): tldraw's script, loaded just before this one, mounts the
// project's whiteboard in the page's one element and talks to the page framing it. With snapshot=1 it is a saved
// version of the whiteboard instead, read only, drawn from what the framing page hands it (frontend/src/snapshot.tsx).
const element = document.getElementById("embed");
const options = {
  projectId: Number(element.dataset.projectId),
  licenseKey: element.dataset.licenseKey || "",
};
if (element.dataset.snapshot === "1") window.mlemTldrawBoard.snapshot(element, options);
else window.mlemTldrawBoard.embed(element, options);
