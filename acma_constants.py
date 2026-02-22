#!/usr/bin/env python3
from __future__ import annotations


DEFAULT_CHUNKSIZE = 200_000
DEFAULT_TABLE_PREFIX = "acma"
DEFAULT_IMPORT_STATE = "TAS"
APP_VERSION = "2026.02.22"
APP_DATA_COMPAT_VERSION = "1"
AUS_STATE_TLAS = ["ACT", "NSW", "NT", "QLD", "SA", "TAS", "VIC", "WA"]
OPS_SITE_REF_TABLE = "ops_site_ref"
OPS_LINK_REF_TABLE = "ops_link_ref"
OPS_SITE_RECON_TABLE = "ops_site_reconcile"
OPS_LINK_INFERRED_TABLE = "ops_link_inferred"
OPS_LICENCE_STATUS_TABLE = "ops_licence_status"
OPS_DEVICE_STATUS_TABLE = "ops_device_status"
OPS_RADIO_CLASS_TABLE = "ops_radio_classification"
OPS_LINK_FACT_TABLE = "ops_link_fact"
OPS_LINK_LICENCE_TABLE = "ops_link_licence"
OPS_SITE_INTEL_TABLE = "ops_site_intel"
OPS_UNRESOLVED_TABLE = "ops_unresolved_queue"
OPS_APP_META_TABLE = "ops_app_meta"
MAP_HTML = """<!doctype html>
<html>
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <style>
    html, body, #map { height: 100%; margin: 0; padding: 0; cursor: crosshair; }
    .leaflet-container, .leaflet-container * { cursor: crosshair !important; }
    #msg {
      position: absolute;
      top: 8px;
      left: 8px;
      z-index: 1000;
      background: rgba(255,255,255,0.9);
      border: 1px solid #d0d0d0;
      border-radius: 4px;
      padding: 6px 8px;
      font-family: sans-serif;
      font-size: 12px;
      display: none;
    }
    .site-label {
      background: rgba(255,255,255,0.85);
      border: 1px solid #bbb;
      border-radius: 3px;
      color: #222;
      padding: 1px 4px;
      font-size: 10px;
    }
  </style>
</head>
<body>
  <div id="map"></div>
  <div id="msg"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    (function () {
      var msg = document.getElementById("msg");
      var map = null;
      var markersLayer = null;
      var linksLayer = null;
      var outlineLayer = null;
      var tileLayer = null;
      var lastStatusReason = "initializing";
      var state = {
        rows: [],
        links: [],
        labelMode: "off",
        useTiles: true,
        showSites: true,
        showLinks: true,
        panEnabled: true,
        lastMouseLat: null,
        lastMouseLon: null
      };

      function setMessage(text) {
        msg.style.display = "block";
        msg.textContent = text;
      }

      function clearMessage() {
        msg.style.display = "none";
        msg.textContent = "";
      }

      function getStatus() {
        if (!map) {
          return {
            available: false,
            reason: lastStatusReason,
            zoom: null,
            centerLat: null,
            centerLon: null,
            mouseLat: state.lastMouseLat,
            mouseLon: state.lastMouseLon
          };
        }
        var c = map.getCenter();
        return {
          available: true,
          reason: "",
          zoom: map.getZoom(),
          centerLat: c ? c.lat : null,
          centerLon: c ? c.lng : null,
          mouseLat: state.lastMouseLat,
          mouseLon: state.lastMouseLon
        };
      }

      window.acmaGetStatus = function () {
        return getStatus();
      };

      function setPan(enabled) {
        state.panEnabled = !!enabled;
        if (!map) return;
        if (state.panEnabled) {
          map.dragging.enable();
          map.scrollWheelZoom.enable();
          map.doubleClickZoom.enable();
        } else {
          map.dragging.disable();
          map.scrollWheelZoom.disable();
          map.doubleClickZoom.disable();
        }
      }

      function setTiles(enabled) {
        state.useTiles = !!enabled;
        if (!map || !tileLayer) return;
        if (state.useTiles) {
          if (!map.hasLayer(tileLayer)) tileLayer.addTo(map);
        } else {
          if (map.hasLayer(tileLayer)) map.removeLayer(tileLayer);
        }
      }

      function clearMarkers() {
        if (markersLayer) {
          markersLayer.clearLayers();
        }
      }

      function clearLinks() {
        if (linksLayer) {
          linksLayer.clearLayers();
        }
      }

      function drawMarkers() {
        if (!map || !markersLayer) return;
        clearMarkers();
        if (!state.showSites) return;
        var rows = state.rows || [];
        for (var i = 0; i < rows.length; i += 1) {
          var r = rows[i];
          var lat = Number(r.lat);
          var lon = Number(r.lon);
          if (!isFinite(lat) || !isFinite(lon)) continue;
          var marker = L.circleMarker([lat, lon], {
            radius: 3,
            color: "#005a9c",
            weight: 1,
            fillColor: "#1f78b4",
            fillOpacity: 0.8
          });
          var title = r.name || r.site_id || "Site";
          var popup = "<b>" + title + "</b><br/>SITE_ID: " + (r.site_id || "") +
            "<br/>STATE: " + (r.state || "") +
            "<br/>POSTCODE: " + (r.postcode || "") +
            "<br/>CLIENT_NO: " + (r.client_no || "") +
            "<br/>CLIENT: " + (r.client_name || "");
          marker.bindPopup(popup);
          if (state.labelMode === "selected") {
            marker.bindTooltip(title, { permanent: false, direction: "top", className: "site-label" });
          } else if (state.labelMode === "all") {
            marker.bindTooltip(title, { permanent: true, direction: "top", className: "site-label" });
          }
          marker.addTo(markersLayer);
        }
      }

      function drawLinks() {
        if (!map || !linksLayer) return;
        clearLinks();
        if (!state.showLinks) return;
        var links = state.links || [];
        for (var i = 0; i < links.length; i += 1) {
          var r = links[i];
          var lat1 = Number(r.lat1);
          var lon1 = Number(r.lon1);
          var lat2 = Number(r.lat2);
          var lon2 = Number(r.lon2);
          if (!isFinite(lat1) || !isFinite(lon1) || !isFinite(lat2) || !isFinite(lon2)) continue;
          var conf = String(r.confidence || "").toLowerCase();
          var color = "#d95f02";
          if (conf === "high") color = "#1b9e77";
          if (conf === "low") color = "#7570b3";
          var line = L.polyline([[lat1, lon1], [lat2, lon2]], {
            color: color,
            weight: 2,
            opacity: 0.85
          });
          var popup = "<b>Link</b><br/>LICENCE_NO: " + (r.licence_no || "") +
            "<br/>SITE_A: " + (r.site_a_id || "") +
            "<br/>SITE_B: " + (r.site_b_id || "") +
            "<br/>CONFIDENCE: " + (r.confidence || "") +
            "<br/>MAPPING: " + (r.mapping_status || "") +
            "<br/>CLIENT_NO: " + (r.inferred_client_no || "") +
            "<br/>CLIENT: " + (r.inferred_client_name || "");
          line.bindPopup(popup);
          line.addTo(linksLayer);
        }
      }

      function fitAll() {
        if (!map) return;
        var bounds = [];
        var rows = state.rows || [];
        for (var i = 0; i < rows.length; i += 1) {
          var lat = Number(rows[i].lat);
          var lon = Number(rows[i].lon);
          if (isFinite(lat) && isFinite(lon)) bounds.push([lat, lon]);
        }
        var links = state.links || [];
        for (var j = 0; j < links.length; j += 1) {
          var lat1 = Number(links[j].lat1);
          var lon1 = Number(links[j].lon1);
          var lat2 = Number(links[j].lat2);
          var lon2 = Number(links[j].lon2);
          if (isFinite(lat1) && isFinite(lon1)) bounds.push([lat1, lon1]);
          if (isFinite(lat2) && isFinite(lon2)) bounds.push([lat2, lon2]);
        }
        if (!bounds.length) {
          if (outlineLayer) map.fitBounds(outlineLayer.getBounds().pad(0.1));
          return;
        }
        map.fitBounds(bounds, { padding: [20, 20] });
      }

      window.acmaSetData = function (payload) {
        payload = payload || {};
        state.rows = payload.rows || [];
        state.links = payload.links || [];
        state.labelMode = payload.labelMode || "off";
        state.showSites = payload.showSites !== false;
        state.showLinks = payload.showLinks !== false;
        setTiles(payload.useTiles !== false);
        setPan(payload.panEnabled !== false);
        drawMarkers();
        drawLinks();
        if (payload.fitAll) fitAll();
      };
      window.acmaZoomIn = function () { if (map) map.zoomIn(); };
      window.acmaZoomOut = function () { if (map) map.zoomOut(); };
      window.acmaFitAll = fitAll;
      window.acmaSetPan = setPan;
      window.acmaSetTiles = setTiles;
      window.acmaSetLabelMode = function (mode) {
        state.labelMode = mode || "off";
        drawMarkers();
      };
      window.acmaSetShowSites = function (enabled) {
        state.showSites = !!enabled;
        drawMarkers();
      };
      window.acmaSetShowLinks = function (enabled) {
        state.showLinks = !!enabled;
        drawLinks();
      };

      function bootMap() {
        if (!window.L) {
          return false;
        }
        map = L.map("map", { zoomControl: false }).setView([-25.5, 134.5], 4);
        markersLayer = L.layerGroup().addTo(map);
        linksLayer = L.layerGroup().addTo(map);
        var ausOutlineGeo = {
        "type": "FeatureCollection",
        "features": [
          {
            "type": "Feature",
            "properties": {"name": "Australia (low detail)"},
            "geometry": {
              "type": "Polygon",
              "coordinates": [[
                [113.0, -10.0], [154.0, -10.0], [154.0, -44.8], [113.0, -44.8], [113.0, -10.0]
              ]]
            }
          },
          {
            "type": "Feature",
            "properties": {"name": "Tasmania (low detail)"},
            "geometry": {
              "type": "Polygon",
              "coordinates": [[
                [143.7, -39.0], [148.65, -39.0], [148.65, -44.25], [143.7, -44.25], [143.7, -39.0]
              ]]
            }
          }
        ]
      };
        outlineLayer = L.geoJSON(ausOutlineGeo, {
          style: { color: "#707070", weight: 1, fillColor: "#efefef", fillOpacity: 0.08 }
        }).addTo(map);

        tileLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 19,
          attribution: "&copy; OpenStreetMap contributors"
        });
        tileLayer.addTo(map);

        map.on("mousemove", function (e) {
          if (e && e.latlng) {
            state.lastMouseLat = e.latlng.lat;
            state.lastMouseLon = e.latlng.lng;
          }
        });
        map.on("mouseout", function () {
          state.lastMouseLat = null;
          state.lastMouseLon = null;
        });

        lastStatusReason = "";
        clearMessage();
        fitAll();
        return true;
      }

      if (!bootMap()) {
        var fallback = document.createElement("script");
        fallback.src = "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js";
        fallback.onload = function () {
          if (!bootMap()) {
            lastStatusReason = "leaflet_unavailable";
            setMessage("Map library failed to load (check internet or WebEngine setup).");
          }
        };
        fallback.onerror = function () {
          lastStatusReason = "leaflet_unavailable";
          setMessage("Map library failed to load (check internet or WebEngine setup).");
        };
        document.head.appendChild(fallback);
      }
    })();
  </script>
</body>
</html>
"""
