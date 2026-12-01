import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { HeartbeatIndicator } from "../components/HeartbeatIndicator";

describe("HeartbeatIndicator UI/UX Component", () => {
  it("affiche l'indicateur en ligne avec l'animation de battement", () => {
    render(<HeartbeatIndicator status="online" label="Système en ligne" detail="Connexion OK" />);
    const indicator = screen.getByTestId("heartbeat-indicator");
    expect(indicator).toBeTruthy();
    expect(indicator.getAttribute("data-status")).toBe("online");
    expect(indicator.getAttribute("data-animated")).toBe("true");
    expect(screen.getByText("Système en ligne")).toBeTruthy();
    expect(screen.getByText("Connexion OK")).toBeTruthy();
  });

  it("gère le statut hors ligne sans animation de ping", () => {
    render(<HeartbeatIndicator status="offline" label="Hors ligne" />);
    const indicator = screen.getByTestId("heartbeat-indicator");
    expect(indicator.getAttribute("data-status")).toBe("offline");
    expect(indicator.getAttribute("data-animated")).toBe("false");
    expect(screen.getByText("Hors ligne")).toBeTruthy();
  });

  it("gère les statuts occupés et alerte", () => {
    const { rerender } = render(<HeartbeatIndicator status="busy" label="Travaille" />);
    expect(screen.getByTestId("heartbeat-indicator").getAttribute("data-status")).toBe("busy");

    rerender(<HeartbeatIndicator status="alert" label="Alerte critique" />);
    expect(screen.getByTestId("heartbeat-indicator").getAttribute("data-status")).toBe("alert");
    expect(screen.getByText("Alerte critique")).toBeTruthy();
  });
});
