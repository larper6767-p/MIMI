# Vendored VRM web dependencies

These files are committed so the VRM renderer works offline with no CDN.

| Package | Pinned version | Licence | Source |
|---|---|---|---|
| three.js | **0.186.0** | MIT | `https://registry.npmjs.org/three/-/three-0.186.0.tgz` |
| @pixiv/three-vrm | **3.6.1** | MIT | `https://registry.npmjs.org/@pixiv/three-vrm/-/three-vrm-3.6.1.tgz` |

`@pixiv/three-vrm@3.6.1` declares its peer dependency as `three >=0.137`.
It was developed against `three ^0.186.0` (its own devDependency and README
example), so this checkout pins **three 0.186.0**.

## Files

```
three/build/three.module.js
three/build/three.core.js
three/examples/jsm/loaders/GLTFLoader.js
three/examples/jsm/utils/BufferGeometryUtils.js
three/examples/jsm/utils/SkeletonUtils.js
three/LICENSE

three-vrm/three-vrm.module.min.js
three-vrm/LICENSE
```

`GLTFLoader.js` is kept under `examples/jsm/` so its relative imports of
`../utils/BufferGeometryUtils.js` and `../utils/SkeletonUtils.js` resolve.

## Integrity

npm tarball metadata:

- three 0.186.0: shasum `08f70ce80dffa9247a567b421165bec630e86f8d`,
  integrity `sha512-cr/fIM2ddMSVbYVgkfD4jLJv7Fh/8ZTjvo+7gQeSVGUZHxpx9FDwoL5iC7hUz/LiRA8wMbqfnb90xKfm1/HHkQ==`
- @pixiv/three-vrm 3.6.1: shasum `3d479ac2995756677510f03499afc8b7ef6468be`,
  integrity `sha512-m0/KdQNOssvZG3qMdXh0j5RXKDAWrC8V5+jPcW2TtX/QlUSEPPKHtBDOHuS+CMV6UDu+lbQeEcvDvhenyLyv6g==`

SHA-256 of the committed files:

```
9052042d676cb0fdc1ddfefe193053f34b7ac0513a616fdac4535d49987812ea  three/build/three.module.js
9edde002b066a9a05676a6127f67735b62baf399bdea529f2f7e31657da769e6  three/build/three.core.js
131c0f78c01d19368ae495caa65b3adaa10487810a36a05bb5901b769a35ac16  three/examples/jsm/loaders/GLTFLoader.js
9fb63427ce6641fa14fd0baff9cc4d1b5f9c3d85fd084bf2e90e803c44ec1797  three/examples/jsm/utils/BufferGeometryUtils.js
b1632a703206c3d830de9fcbe515696770d04b71a15ee6b50afa6d2c3298c86f  three/examples/jsm/utils/SkeletonUtils.js
461425635022d4aa198911fcfa2a3ef6d38b1b2c8e91caa37b8fc8f1a10d6512  three-vrm/three-vrm.module.min.js
```

The two `LICENSE` files are the upstream MIT texts.
