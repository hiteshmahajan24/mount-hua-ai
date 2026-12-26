import poster from "../assets/player/player_bg_skytemple.jpg";

export default function BackgroundVideo() {

  return (

    <video
      poster={poster}

      playsInline
      autoPlay
      muted
      loop

      className="
        absolute
        inset-0
        w-full
        h-full
        object-cover
      "
      style={{
        filter:
          "contrast(1.1) saturate(1.1)"
      }}

    >

      <source

        src="/theme/background.mp4"

        type="video/mp4"

      />

    </video>

  );

}
