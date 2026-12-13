/* Generic web adapter. Not held to the pass bar; every item it produces is low confidence. */
OG.registerAdapter({
  id: "generic_web",
  version: "0.1.0",
  vendor: "generic_web",
  detect: () => 0.1,
  formRoot: (doc) => doc.querySelector("main form") || doc.querySelector("form") || doc.querySelector("main") || doc.body,
  sectionSelector: "h1,h2,h3,h4,legend,[role=heading]",
  questionContainerSelector: null,
  listPages: () => [],
  safeNavSelectors: [],
  safeExpandSelectors: ["details > summary", "[aria-expanded=false][aria-controls]"],
  submitDenylist: [],
  scaffoldSelector: "nav, header, footer, [role=navigation], [role=status], .progress, .breadcrumb",
  scaffoldReason: () => "navigation",
  readFormDefinition: () => null,
  writeAllowlist: [],
});
