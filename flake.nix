{
  description = "Nix flake for hyprpaper-randomizer";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      eachSystem = f:
        nixpkgs.lib.foldl' nixpkgs.lib.recursiveUpdate { } (
          map (system: nixpkgs.lib.mapAttrs (_: value: { ${system} = value; }) (f system)) systems
        );
    in eachSystem (system: let
        pkgs = nixpkgs.legacyPackages.${system};
        pythonPackages = pkgs.python3Packages;

        pname = "hyprpaper-randomizer";
        description = "Wallpaper randomizer for hyprpaper with a bunch of useful features";
        version = "1.0.0";

        pythonDeps = ps: with ps; [
          pillow
          argcomplete
        ];

        app = pythonPackages.buildPythonApplication {
          inherit pname description version;
          pyproject = false;

          src = pkgs.lib.fileset.toSource {
            root = ./.;
            fileset = pkgs.lib.fileset.difference ./. (
              pkgs.lib.fileset.unions [
                ./flake.nix
                ./flake.lock
              ]
            );
          };

          dependencies = pythonDeps pythonPackages;

          nativeBuildInputs = [
            pkgs.makeWrapper
            pythonPackages.argcomplete
          ];

          installPhase = ''
            runHook preInstall

            mkdir -p $out/share/${pname} $out/bin
            cp -r . $out/share/${pname}/
            chmod +x $out/share/${pname}/${pname}.py

            ln -s $out/share/${pname}/${pname}.py $out/bin/${pname}

            wrapProgram $out/bin/${pname} \
              --prefix PYTHONPATH : "${pythonPackages.makePythonPath (pythonDeps pythonPackages)}:$out/share/${pname}" \
              --prefix PATH : "${pkgs.lib.makeBinPath [ pkgs.python3 pkgs.imagemagick ]}"

            mkdir -p $out/share/bash-completion/completions
            register-python-argcomplete ${pname} > $out/share/bash-completion/completions/${pname}

            mkdir -p $out/share/zsh/site-functions
            register-python-argcomplete -s zsh ${pname} > $out/share/zsh/site-functions/_${pname}

            runHook postInstall
          '';

          meta = {
            description = description;
            mainProgram = pname;
          };
        };
      in
      {
        formatter = pkgs.nixfmt-rfc-style;

        packages = {
          default = app;
          hyprpaper-randomizer = app;
        };

        apps.default = {
          type = "app";
          program = "${app}/bin/${pname}";
        };

        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            (python3.withPackages (ps: (pythonDeps ps) ))
            pyright
            sqlite
            imagemagick
            git
          ];

          shellHook = ''
            echo "Python dev environment ready"
            echo "try: python3 ${pname}.py"
            eval "$(register-python-argcomplete ${pname}.py)"
          '';
        };

        checks.default = app;
      }
    );
}
