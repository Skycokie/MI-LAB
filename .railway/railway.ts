import { defineRailway, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "market-institutional-lab";
export default defineRailway(() => {
  const marketInstitutionalLab = service("backend", {
    // dockerfilePath from CaC: "Dockerfile"
    // builder from CaC: "DOCKERFILE"
    healthcheck: "/",
    healthcheckTimeout: 60,
  });

  const frontend = service("frontend", {
    // Built from frontend/Dockerfile via CLI path-as-root deploys
    healthcheck: "/",
    healthcheckTimeout: 90,
  });

  return project("MI-LAB", {
    variables: { managed: false },
    resources: [marketInstitutionalLab, frontend],
  });
});
