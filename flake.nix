{
  description = "Label editor for the CLabel CT221B";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      python = pkgs.python3.withPackages (p: with p; [
        pyside6
        pyusb
        openpyxl
        segno
        python-barcode
        mcp
      ]);
      desktop = pkgs.makeDesktopItem {
        name = "clabel";
        desktopName = "CLabel";
        comment = "Make and print labels";
        exec = "clabel %f";
        icon = "printer";
        categories = [ "Office" "Utility" ];
      };
    in
    {
      packages.${system}.default = pkgs.stdenvNoCC.mkDerivation {
        pname = "clabel";
        version = "0.3.0";
        src = ./.;
        nativeBuildInputs = [ pkgs.qt6.wrapQtAppsHook pkgs.makeWrapper ];
        buildInputs = [ pkgs.qt6.qtbase pkgs.qt6.qtwayland pkgs.qt6.qtsvg ];
        dontWrapQtApps = true;
        doCheck = true;
        checkPhase = ''
          QT_QPA_PLATFORM=offscreen HOME=$TMPDIR \
          QT_PLUGIN_PATH=${pkgs.qt6.qtbase}/${pkgs.qt6.qtbase.qtPluginPrefix} \
          FONTCONFIG_FILE=${pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; }} \
            ${python}/bin/python -m unittest discover -s tests -t .
        '';
        installPhase = ''
          mkdir -p $out/share/clabel $out/bin
          cp -r clabel $out/share/clabel/
          makeWrapper ${python}/bin/python $out/bin/clabel \
            --add-flags "-m clabel" \
            --set PYTHONPATH $out/share/clabel \
            --set-default QT_QPA_PLATFORMTHEME gtk3 \
            --prefix XDG_DATA_DIRS : ${pkgs.gtk3}/share/gsettings-schemas/${pkgs.gtk3.name} \
            --prefix XDG_DATA_DIRS : ${pkgs.gsettings-desktop-schemas}/share/gsettings-schemas/${pkgs.gsettings-desktop-schemas.name} \
            "''${qtWrapperArgs[@]}"
          makeWrapper ${python}/bin/python $out/bin/clabel-mcp \
            --add-flags "-m clabel.server" \
            --set PYTHONPATH $out/share/clabel \
            "''${qtWrapperArgs[@]}"
          cp -r ${desktop}/share/applications $out/share/
        '';
      };

      apps.${system}.mcp = {
        type = "app";
        program = "${self.packages.${system}.default}/bin/clabel-mcp";
      };

      devShells.${system}.default = pkgs.mkShell { packages = [ python ]; };
    };
}
