export default {
  preview: {
    allowedHosts: [".chatgpt.site"],
    proxy: {
      "/api": `http://127.0.0.1:${process.env.ARIA_DEMO_API_PORT ?? "8010"}`,
    },
  },
};
