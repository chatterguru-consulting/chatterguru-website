/* Presentation of committed pilot samples in one fixed local tangent frame. */
(() => {
  const label = document.getElementById("flightSceneStatus");
  try {
    const C = Cesium;
    const viewer = new C.Viewer("flightScene", {
      baseLayer: false, baseLayerPicker: false, geocoder: false,
      homeButton: false, sceneModePicker: false, navigationHelpButton: false,
      animation: false, timeline: false, fullscreenButton: false,
      selectionIndicator: false, infoBox: false, skyBox: false,
      requestRenderMode: true, maximumRenderTimeChange: Infinity,
    });
    const scene = viewer.scene;
    if (scene.sun) scene.sun.show = false;
    if (scene.moon) scene.moon.show = false;
    scene.globe.show = false;
    scene.backgroundColor = C.Color.fromCssColorString("#9ebcda");
    const ground = STUDIO_GROUND_DEM;
    const anchor = C.Cartesian3.fromDegrees(ground.lon0, ground.lat0, ground.base_m);
    const surface = C.Cartesian3.fromDegrees(ground.lon0, ground.lat0);
    const enuToWorld = C.Transforms.eastNorthUpToFixedFrame(surface);
    C.Matrix4.setTranslation(enuToWorld, anchor, enuToWorld);
    const enuAxes = C.Matrix4.getMatrix3(enuToWorld, new C.Matrix3());
    const groundUp = C.Matrix3.getColumn(enuAxes, 2, new C.Cartesian3());
    const groundNorth = C.Matrix3.getColumn(enuAxes, 1, new C.Cartesian3());
    scene.light = new C.DirectionalLight({
      direction: C.Matrix3.multiplyByVector(enuAxes, new C.Cartesian3(0.60, 0.15, -0.79), new C.Cartesian3()),
      intensity: 1.5,
    });
    // The aircraft quaternion maps FRD body axes into NED. The existing GLB
    // is forward/left/up after Cesium's glTF axis correction.
    const nedToEnu = C.Quaternion.fromRotationMatrix(new C.Matrix3(0, 1, 0, 1, 0, 0, 0, 0, -1));
    const modelToBody = C.Quaternion.fromAxisAngle(C.Cartesian3.UNIT_X, Math.PI);
    const nedToWorld = C.Quaternion.multiply(
      C.Quaternion.fromRotationMatrix(enuAxes), nedToEnu, new C.Quaternion()
    );

    const aircraft = viewer.entities.add({
      id: "survey-aircraft",
      name: "Fictional survey aircraft",
      model: {
        uri: SURVEY_MODEL_URI, scale: 1,
        shadows: C.ShadowMode.DISABLED,
      },
    });
    let cameraMode;
    let currentPosition;
    let forward;
    let time;

    function chase() {
      const horizontal = C.Cartesian3.subtract(
        forward, C.Cartesian3.multiplyByScalar(groundUp, C.Cartesian3.dot(forward, groundUp), new C.Cartesian3()),
        new C.Cartesian3()
      );
      const course = C.Cartesian3.magnitudeSquared(horizontal) < 1e-8
        ? groundNorth : C.Cartesian3.normalize(horizontal, horizontal);
      const eye = C.Cartesian3.add(
        C.Cartesian3.subtract(currentPosition, C.Cartesian3.multiplyByScalar(course, 42, new C.Cartesian3()),
          new C.Cartesian3()),
        C.Cartesian3.multiplyByScalar(groundUp, 12, new C.Cartesian3()), new C.Cartesian3()
      );
      const aim = C.Cartesian3.add(
        C.Cartesian3.add(
          currentPosition, C.Cartesian3.multiplyByScalar(course, 10, new C.Cartesian3()), new C.Cartesian3()
        ),
        C.Cartesian3.multiplyByScalar(groundUp, 4, new C.Cartesian3()), new C.Cartesian3()
      );
      const direction = C.Cartesian3.normalize(C.Cartesian3.subtract(aim, eye, new C.Cartesian3()),
        new C.Cartesian3());
      viewer.camera.setView({destination: eye, orientation: {direction, up: groundUp}});
    }

    function startInspection() {
      viewer.camera.lookAt(currentPosition, new C.HeadingPitchRange(-0.55, -0.42, 210));
      viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
    }

    function setCamera(mode) {
      if (mode === cameraMode || (mode !== "chase" && mode !== "inspect")) return;
      cameraMode = mode;
      scene.screenSpaceCameraController.enableInputs = mode === "inspect";
      if (currentPosition) {
        if (mode === "chase") {
          chase();
        } else {
          startInspection();
        }
      }
      scene.requestRender();
    }

    function applySample(sample) {
      const first = currentPosition === undefined;
      const [north, east, down] = sample.positionNedM;
      const [w, x, y, z] = sample.bodyToNedWxyz;
      const bodyToNed = new C.Quaternion(x, y, z, w);
      const orientation = C.Quaternion.multiply(
        nedToWorld, C.Quaternion.multiply(bodyToNed, modelToBody, new C.Quaternion()), new C.Quaternion()
      );
      currentPosition = C.Matrix4.multiplyByPoint(enuToWorld, new C.Cartesian3(east, north, -down),
        new C.Cartesian3());
      forward = C.Matrix3.getColumn(C.Matrix3.fromQuaternion(orientation), 0, new C.Cartesian3());
      aircraft.position = currentPosition;
      aircraft.orientation = orientation;
      time = sample.timeS;
      if (cameraMode === "chase") {
        chase();
      } else if (first) {
        startInspection();
      }
      scene.requestRender();
      return true;
    }

    function modelReady(collection) {
      for (let i = 0; i < collection.length; i += 1) {
        const primitive = collection.get(i);
        if (primitive instanceof C.Model && primitive.ready) return true;
        if (primitive instanceof C.PrimitiveCollection && modelReady(primitive)) return true;
      }
      return false;
    }

    // The browser has no clock or control authority over the aircraft.
    window.surveyFlight = {
      applySample,
      setCamera,
      inspect() {
        const coords = value => value && [value.x, value.y, value.z];
        const orientation = aircraft.orientation?.getValue(viewer.clock.currentTime);
        return {time, cameraMode, position: coords(currentPosition), forward: coords(forward),
          orientation: orientation && [orientation.x, orientation.y, orientation.z, orientation.w],
          camera: coords(viewer.camera.positionWC), modelReady: modelReady(scene.primitives),
          terrainReady: terrain.ready};
      },
    };
    scene.renderError.addEventListener((_scene, error) => {
      window.surveyFlight = null;
      label.textContent = "3D view unavailable";
      document.body.dataset.flightSceneError = String(error);
    });
    setCamera("chase");
    label.textContent = "Fictional valley";

    // Original illustration draped over the existing DEM. Parcels and stream
    // are visual cues for motion; they are not source map or sensor data.
    function paintValley() {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 2048;
      const ctx = canvas.getContext("2d");
      ctx.scale(2, 2);
      ctx.fillStyle = "#58724b";
      ctx.fillRect(0, 0, 1024, 1024);
      const fields = ["#6e8659", "#7f9055", "#66804f", "#82955e", "#a7a16b", "#596e46"];
      for (let row = 0; row < 24; row += 1) {
        const h = 43;
        let x = -30 + (row % 3) * 9;
        for (let col = 0; x < 1024; col += 1) {
          const width = 24 + ((row * 107 + col * 47) % 74);
          ctx.fillStyle = fields[(row * 17 + col * 11 + (col % 3)) % fields.length];
          ctx.fillRect(x + 1, row * h + 1, width - 2, h - 2);
          if ((row + col) % 4 === 0) {
            ctx.fillStyle = "#465c3d35";
            for (let u = 4; u < width - 1; u += 4) ctx.fillRect(x + u, row * h + 2, 1, h - 4);
          }
          if ((row * 13 + col) % 3 === 0) {
            ctx.fillStyle = "#344b38";
            for (let u = 4; u < width - 2; u += 2.8) {
              ctx.beginPath();
              ctx.ellipse(x + u, row * h + 1 + (u % 1.3), 1.7, 1.1, 0, 0, Math.PI * 2);
              ctx.fill();
            }
          }
          x += width;
        }
      }
      ctx.beginPath();
      ctx.moveTo(530, -10);
      ctx.bezierCurveTo(210, 205, 780, 332, 542, 575);
      ctx.bezierCurveTo(437, 727, 494, 838, 637, 1034);
      ctx.strokeStyle = "#405b3a";
      ctx.lineWidth = 42;
      ctx.stroke();
      ctx.strokeStyle = "#47788a";
      ctx.lineWidth = 17;
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-10, 663);
      ctx.bezierCurveTo(300, 652, 470, 712, 645, 668);
      ctx.bezierCurveTo(790, 628, 885, 647, 1034, 582);
      ctx.strokeStyle = "#494942";
      ctx.lineWidth = 2.4;
      ctx.stroke();
      ctx.strokeStyle = "#a99e83";
      ctx.lineWidth = 1;
      ctx.stroke();
      return canvas;
    }

    // Draw the bounded DEM in the same tangent plane as the pilot sample.
    // A synchronous primitive keeps this local scene independent of globe tile workers.
    const {nx, ny} = ground;
    const positions = new Float64Array(nx * ny * 3);
    const textureCoordinates = new Float32Array(nx * ny * 2);
    const indices = C.IndexDatatype.createTypedArray(nx * ny, 6 * (nx - 1) * (ny - 1));
    let index = 0;
    for (let y = 0; y < ny; y += 1) {
      for (let x = 0; x < nx; x += 1) {
        const vertex = y * nx + x;
        positions.set([ground.x_min_m + x * ground.dx_m, ground.y_min_m + y * ground.dy_m,
          ground.elevation_m[vertex]], 3 * vertex);
        textureCoordinates.set([x / (nx - 1), y / (ny - 1)], 2 * vertex);
        if (x < nx - 1 && y < ny - 1) {
          indices.set([vertex, vertex + 1, vertex + nx, vertex + 1, vertex + nx + 1, vertex + nx], index);
          index += 6;
        }
      }
    }
    const terrainGeometry = C.GeometryPipeline.computeNormal(new C.Geometry({
      attributes: {
        position: new C.GeometryAttribute({
          componentDatatype: C.ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions,
        }),
        st: new C.GeometryAttribute({
          componentDatatype: C.ComponentDatatype.FLOAT, componentsPerAttribute: 2, values: textureCoordinates,
        }),
      },
      indices,
      primitiveType: C.PrimitiveType.TRIANGLES,
      boundingSphere: C.BoundingSphere.fromVertices(positions),
    }));
    const terrain = scene.primitives.add(new C.Primitive({
      geometryInstances: new C.GeometryInstance({geometry: terrainGeometry, modelMatrix: enuToWorld}),
      appearance: new C.MaterialAppearance({
        materialSupport: C.MaterialAppearance.MaterialSupport.TEXTURED,
        material: C.Material.fromType("Image", {image: paintValley()}),
        translucent: false,
      }),
      asynchronous: false,
    }));
    scene.requestRender();
  } catch (error) {
    window.surveyFlight = null;
    label.textContent = "3D view unavailable";
    document.body.dataset.flightSceneError = String(error);
  }
})();
