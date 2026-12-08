import type { APIRoute } from "astro";
import { loadEduHubSkills } from "../../lib/eduhub";

export const prerender = true;

export const GET: APIRoute = () => {
  const skills = loadEduHubSkills();
  return new Response(
    JSON.stringify(
      {
        count: skills.length,
        skills,
      },
      null,
      2,
    ) + "\n",
    {
      headers: {
        "Content-Type": "application/json; charset=utf-8",
      },
    },
  );
};
